package com.toy.networkplayer.data

import android.media.MediaCodecInfo
import android.media.MediaCodecList
import android.os.Build
import org.videolan.libvlc.MediaPlayer
import org.videolan.libvlc.interfaces.IMedia
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * 재생 문제가 생긴 순간의 상태를 글로 남긴다: 영상/소리 형식, 이 폰의 하드웨어 디코더가 그 형식을 풀 수 있는지,
 * 엔진 통계(풀어낸/보여준/버린 화면 수, 깨진 데이터), 엔진 오류 기록, 그리고 그걸로 내린 판단.
 * PC에서 원본을 어떻게 고칠지(재포장이면 되는지, 재인코딩이 필요한지) 정하는 데 쓴다.
 */
object PlaybackDiagnosis {

    class Report(val verdict: String, val text: String)

    private val timeFmt = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.KOREA)

    /** libVLC 코덱 이름(fourcc) → 안드로이드 디코더 종류. */
    private fun mimeOf(codec: String): String? = when (codec.trim().lowercase()) {
        "h264", "avc1", "avc" -> "video/avc"
        "hevc", "hev1", "hvc1", "h265" -> "video/hevc"
        "av01", "av1" -> "video/av01"
        "vp90", "vp9" -> "video/x-vnd.on2.vp9"
        "vp80", "vp8" -> "video/x-vnd.on2.vp8"
        "mp4v", "xvid", "divx", "dx50" -> "video/mp4v-es"
        "mpgv", "mp2v", "mpeg2" -> "video/mpeg2"
        "h263", "s263" -> "video/3gpp"
        else -> null
    }

    private fun isHardware(info: MediaCodecInfo): Boolean =
        if (Build.VERSION.SDK_INT >= 29) info.isHardwareAccelerated && !info.isSoftwareOnly
        else !info.name.lowercase().let { it.startsWith("omx.google.") || it.startsWith("c2.android.") }

    /** 10비트(메인10, High10) 영상인지. libVLC는 스트림의 profile 번호를 그대로 준다. */
    private fun isTenBit(mime: String, profile: Int): Boolean = when (mime) {
        "video/hevc" -> profile == 2
        "video/avc" -> profile == 110 || profile == 122 || profile == 244
        "video/x-vnd.on2.vp9" -> profile == 2 || profile == 3
        else -> false
    }

    private fun supportsTenBit(caps: MediaCodecInfo.CodecCapabilities, mime: String): Boolean {
        val wanted = when (mime) {
            "video/hevc" -> setOf(MediaCodecInfo.CodecProfileLevel.HEVCProfileMain10, MediaCodecInfo.CodecProfileLevel.HEVCProfileMain10HDR10)
            "video/avc" -> setOf(MediaCodecInfo.CodecProfileLevel.AVCProfileHigh10)
            "video/x-vnd.on2.vp9" -> setOf(MediaCodecInfo.CodecProfileLevel.VP9Profile2, MediaCodecInfo.CodecProfileLevel.VP9Profile2HDR)
            else -> emptySet()
        }
        return caps.profileLevels.any { it.profile in wanted }
    }

    /** 이 폰의 하드웨어 디코더가 이 영상을 풀 수 있는지. 결과와 한 줄 설명. null이면 판단할 수 없음. */
    fun hardwareSupport(codec: String, width: Int, height: Int, fps: Double, profile: Int): Pair<Boolean, String>? {
        val mime = mimeOf(codec) ?: return null
        val decoders = runCatching { MediaCodecList(MediaCodecList.REGULAR_CODECS).codecInfos }.getOrNull() ?: return null
        val hw = decoders.filter { !it.isEncoder && isHardware(it) && it.supportedTypes.any { t -> t.equals(mime, true) } }
        if (hw.isEmpty()) return false to "이 폰에는 $mime 하드웨어 디코더가 없어요"
        val tenBit = isTenBit(mime, profile)
        for (d in hw) {
            val caps = runCatching { d.getCapabilitiesForType(mime) }.getOrNull() ?: continue
            val v = caps.videoCapabilities ?: continue
            val sizeOk = width <= 0 || height <= 0 || v.isSizeSupported(width, height)
            val rateOk = width <= 0 || height <= 0 || fps <= 0 || runCatching { v.areSizeAndRateSupported(width, height, fps) }.getOrDefault(true)
            val depthOk = !tenBit || supportsTenBit(caps, mime)
            if (sizeOk && rateOk && depthOk) return true to "하드웨어 디코더 ${d.name}가 풀 수 있어요"
        }
        val why = buildList {
            if (tenBit) add("10비트")
            if (width > 0) add("${width}x$height")
            if (fps > 0) add("%.0f프레임".format(fps))
        }.joinToString(" ")
        return false to "하드웨어 디코더가 있지만 이 조건($why)은 못 풀어요"
    }

    private fun tracks(player: MediaPlayer): List<IMedia.Track> {
        val media = player.media ?: return emptyList()
        return try {
            (0 until media.trackCount).mapNotNull { media.getTrack(it) }
        } finally {
            media.release()
        }
    }

    private fun stats(player: MediaPlayer): IMedia.Stats? {
        val media = player.media ?: return null
        return try { media.stats } finally { media.release() }
    }

    /** 이 앱이 남긴 재생 엔진 기록 중 오류/경고 줄 몇 개. 읽을 수 없으면 빈 목록. */
    private fun engineLog(max: Int = 25): List<String> = runCatching {
        val p = ProcessBuilder("logcat", "-d", "-v", "time", "-t", "1500").redirectErrorStream(true).start()
        val lines = p.inputStream.bufferedReader().readLines()
        p.destroy()
        lines.filter { l ->
            val low = l.lowercase()
            (" e/" in low || " w/" in low) && ("vlc" in low || "mediacodec" in low || "codec" in low || "avcodec" in low)
        }.takeLast(max)
    }.getOrDefault(emptyList())

    /**
     * 지금 상태를 진단한다. [event]는 무슨 일이 있었는지(예: "화면이 안 나옴"), [decoderLabel]은 쓰던 디코더 방식.
     */
    fun capture(server: ServerConfig, entry: SmbEntry, player: MediaPlayer, event: String, decoderLabel: String, softwareFallback: Boolean): Report {
        val all = runCatching { tracks(player) }.getOrDefault(emptyList())
        val video = all.filterIsInstance<IMedia.VideoTrack>().firstOrNull() ?: runCatching { player.currentVideoTrack }.getOrNull()
        val audios = all.filterIsInstance<IMedia.AudioTrack>()
        val st = runCatching { stats(player) }.getOrNull()
        val fps = video?.let { if (it.frameRateDen > 0) it.frameRateNum.toDouble() / it.frameRateDen else 0.0 } ?: 0.0
        val hw = video?.let { hardwareSupport(it.codec ?: "", it.width, it.height, fps, it.profile) }

        val verdict = when {
            video == null && all.isEmpty() && (st?.readBytes ?: 0) == 0 -> "파일을 열지 못했어요. 연결이나 경로 문제일 수 있어요. PC에서 파일이 있는지, 공유폴더에 접근되는지 확인해 주세요."
            video == null -> "영상 트랙을 찾지 못했어요. 파일이 깨졌을 수 있어요. LessCut으로 다시 포장해 보세요."
            hw != null && !hw.first -> "이 폰이 하드웨어로 풀 수 없는 형식이에요(${hw.second}). LessCut '재인코딩'으로 H.264 8비트로 바꾸면 해결돼요."
            (st?.demuxCorrupted ?: 0) > 0 || (st?.demuxDiscontinuity ?: 0) > 3 -> "파일 안의 데이터가 깨진 곳이 있어요(깨짐 ${st?.demuxCorrupted ?: 0}, 끊김 ${st?.demuxDiscontinuity ?: 0}). LessCut '무손실 재포장'으로 먼저 고쳐 보고, 안 되면 재인코딩하세요."
            st != null && st.decodedVideo > 0 && st.displayedPictures == 0 -> "영상은 풀리는데 화면에 못 붙었어요. 앱 쪽 문제일 수 있어요. 재생 옵션에서 디코더를 '소프트웨어'나 '빠름'으로 바꿔 보세요."
            st != null && st.decodedVideo > 0 && st.lostPictures * 5 > st.decodedVideo -> "폰이 버거워서 화면을 많이 버렸어요(버린 화면 ${st.lostPictures}/${st.decodedVideo}). 해상도나 비트레이트를 낮춰 재인코딩하면 좋아요."
            st != null && st.decodedVideo == 0 && st.inputBitrate <= 0f -> "데이터가 들어오지 않았어요. 네트워크나 PC 연결 문제일 수 있어요."
            st != null && st.decodedVideo == 0 -> "데이터는 들어오는데 영상을 하나도 풀지 못했어요. 형식이나 파일 문제예요. LessCut '재인코딩'을 추천해요."
            else -> "뚜렷한 원인을 찾지 못했어요. 엔진 기록을 같이 봐야 해요."
        }

        val text = buildString {
            append("시각: ").append(timeFmt.format(Date())).append('\n')
            append("무슨 일: ").append(event).append(" (재생 위치 ").append(player.time / 1000).append("초)\n")
            append("위치: ").append(PlaybackIssues.location(server, entry)).append('\n')
            append("크기: ").append(entry.size).append(" 바이트\n")
            append("판단: ").append(verdict).append('\n')
            if (video != null) {
                append("영상: ").append(video.codec ?: "?")
                if (!video.originalCodec.isNullOrBlank() && video.originalCodec != video.codec) append(" (").append(video.originalCodec).append(")")
                append(" · ").append(video.width).append('x').append(video.height)
                if (fps > 0) append(" · ").append("%.2f".format(fps)).append("fps")
                if (video.bitrate > 0) append(" · ").append(video.bitrate / 1000).append("kbps")
                append(" · profile ").append(video.profile).append(" level ").append(video.level).append('\n')
            }
            audios.forEach { a ->
                append("소리: ").append(a.codec ?: "?").append(" · ").append(a.channels).append("ch · ").append(a.rate).append("Hz\n")
            }
            hw?.let { append("폰 하드웨어: ").append(if (it.first) "지원" else "미지원").append(" (").append(it.second).append(")\n") }
            append("디코더 방식: ").append(decoderLabel).append(if (softwareFallback) " → 소프트웨어로 바꿔 시도함" else "").append('\n')
            append("기기: ").append(Build.MANUFACTURER).append(' ').append(Build.MODEL).append(" · 안드로이드 ").append(Build.VERSION.RELEASE).append('\n')
            st?.let {
                append("엔진 통계: 풀어낸 화면 ").append(it.decodedVideo)
                    .append(" · 보여준 화면 ").append(it.displayedPictures)
                    .append(" · 버린 화면 ").append(it.lostPictures)
                    .append(" · 깨진 데이터 ").append(it.demuxCorrupted)
                    .append(" · 끊김 ").append(it.demuxDiscontinuity)
                    .append(" · 읽은 양 ").append(it.readBytes / 1024).append("KB\n")
            }
            val log = engineLog()
            if (log.isNotEmpty()) {
                append("엔진 기록:\n")
                log.forEach { append("  ").append(it).append('\n') }
            }
        }
        return Report(verdict, text)
    }
}
