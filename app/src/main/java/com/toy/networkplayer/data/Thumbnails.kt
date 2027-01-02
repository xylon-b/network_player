package com.toy.networkplayer.data

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.MediaMetadataRetriever
import android.os.Build
import android.util.LruCache
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
import java.security.MessageDigest

/**
 * 바둑판 보기용 썸네일.
 * 한 번 만든 썸네일은 앱 저장공간(files/thumbs)에 JPEG로 남겨서 앱을 다시 켜도 다시 만들지 않는다.
 * "이름|용량"이 같으면 같은 영상/사진으로 보고 어느 폴더·하드에 있든 같은 썸네일을 쓴다.
 * (이름만 같고 내용이 다른 파일이 남의 썸네일을 쓰지 않게 용량도 같이 본다.)
 */
object Thumbnails {
    private const val SIZE = 384
    private val cache = object : LruCache<String, Bitmap>(48 * 1024 * 1024) {
        override fun sizeOf(key: String, value: Bitmap) = value.byteCount
    }
    private val failed = mutableSetOf<String>()
    private val gate = Semaphore(4)
    private var dir: File? = null

    fun init(context: Context) {
        if (dir != null) return
        dir = File(context.filesDir, "thumbs").apply { mkdirs() }
    }

    private fun key(name: String, size: Long) = if (size > 0) "${name.lowercase()}|$size" else name.lowercase()

    private fun key(entry: SmbEntry) = key(entry.name, entry.size)

    /**
     * 예전 방식(이름만)으로 저장된 썸네일이 있으면, 처음 찾는 같은 이름의 파일 것으로 옮긴다(복사가 아니라 이동).
     * 그래서 이미 만든 썸네일을 대부분 다시 받지 않고, 같은 이름의 두 번째 파일부터는 새로 만든다.
     */
    private fun adoptLegacy(entry: SmbEntry, target: File): Boolean {
        if (entry.size <= 0 || target.exists()) return false
        val legacy = diskFile(entry.name.lowercase()) ?: return false
        return legacy.exists() && legacy.renameTo(target)
    }

    private fun diskFile(k: String): File? {
        val d = dir ?: return null
        val hash = MessageDigest.getInstance("SHA-1").digest(k.toByteArray()).joinToString("") { "%02x".format(it) }
        return File(d, "$hash.jpg")
    }

    fun cached(server: ServerConfig, entry: SmbEntry): Bitmap? = cache.get(key(entry))

    suspend fun load(server: ServerConfig, entry: SmbEntry): Bitmap? {
        val k = key(entry)
        cache.get(k)?.let { return it }
        synchronized(failed) { if (k in failed) return null }

        // 저장해 둔 썸네일이 있으면 SMB를 건드리지 않고 바로 쓴다.
        val file = diskFile(k)
        if (file != null) withContext(Dispatchers.IO) { synchronized(this@Thumbnails) { adoptLegacy(entry, file) } }
        if (file != null && file.exists()) {
            val saved = withContext(Dispatchers.IO) { BitmapFactory.decodeFile(file.path) }
            if (saved != null) {
                cache.put(k, saved)
                return saved
            }
        }

        val bmp = gate.withPermit {
            runCatching {
                when (entry.kind) {
                    MediaKind.IMAGE -> SmbRepository.loadBitmap(server, entry.path, SIZE)
                    MediaKind.VIDEO -> videoFrame(server, entry)
                    else -> null
                }
            }.getOrNull()
        }
        if (bmp != null) {
            cache.put(k, bmp)
            if (file != null) {
                withContext(Dispatchers.IO) {
                    runCatching {
                        val tmp = File(file.path + ".tmp")
                        FileOutputStream(tmp).use { bmp.compress(Bitmap.CompressFormat.JPEG, 85, it) }
                        tmp.renameTo(file)
                    }
                }
            }
        } else {
            synchronized(failed) { failed += k }
        }
        return bmp
    }

    /** 이름이 바뀐 파일의 썸네일을 새 이름으로 옮긴다. */
    fun renamed(old: SmbEntry, newName: String) {
        val from = key(old)
        val to = key(newName, old.size)
        cache.remove(from)?.let { cache.put(to, it) }
        val src = diskFile(from)
        val dst = diskFile(to)
        if (src != null && dst != null && src.exists()) runCatching { src.renameTo(dst) }
        synchronized(failed) { failed.remove(to) }
    }

    fun deleted(entry: SmbEntry) {
        val k = key(entry)
        cache.remove(k)
        diskFile(k)?.delete()
    }

    /** 저장된 썸네일 전체 크기(바이트). */
    fun diskUsage(): Long = dir?.listFiles()?.sumOf { it.length() } ?: 0L

    fun clearDisk() {
        cache.evictAll()
        synchronized(failed) { failed.clear() }
        dir?.listFiles()?.forEach { it.delete() }
    }

    /** 휴대폰 파일은 경로로, 공유폴더 파일은 SMB로 읽어서 retriever에 물린다. */
    private fun <T> withRetriever(server: ServerConfig, entry: SmbEntry, block: (MediaMetadataRetriever) -> T): T {
        val retriever = MediaMetadataRetriever()
        try {
            if (server.isLocal) {
                retriever.setDataSource(entry.path)
                return block(retriever)
            }
            SmbRepository.openRead(server, entry.path).use { file ->
                val size = file.fileInformation.standardInformation.endOfFile
                retriever.setDataSource(SmbDataSource(file, size))
                return block(retriever)
            }
        } finally {
            runCatching { retriever.release() }
        }
    }

    private suspend fun videoFrame(server: ServerConfig, entry: SmbEntry): Bitmap? = withContext(Dispatchers.IO) {
        withRetriever(server, entry) { retriever ->
            val durationMs = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0L
            WatchHistory.setDuration(entry, durationMs)
            // 첫 장면은 검은 화면인 경우가 많아서 조금 뒤 장면을 쓴다.
            val atUs = (durationMs * 100L).coerceAtMost(30_000_000L)
            // 가능하면 디코더가 처음부터 작은 크기로 뽑게 해서 큰 원본 프레임을 만들지 않는다.
            val frame = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
                retriever.getScaledFrameAtTime(atUs, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, SIZE, SIZE)
            } else {
                retriever.getFrameAtTime(atUs, MediaMetadataRetriever.OPTION_CLOSEST_SYNC)
            } ?: return@withRetriever null
            scaleDown(frame)
        }
    }

    /** 영상 길이만 빠르게 읽는다(랜덤 정렬의 길이 조건용). 결과는 시청 기록에 남긴다. */
    suspend fun probeDuration(server: ServerConfig, entry: SmbEntry): Long = gate.withPermit {
        withContext(Dispatchers.IO) {
            runCatching {
                withRetriever(server, entry) { retriever ->
                    retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0L
                }
            }.getOrDefault(0L).also { WatchHistory.setDuration(entry, it) }
        }
    }

    private fun scaleDown(src: Bitmap): Bitmap {
        val longest = maxOf(src.width, src.height)
        if (longest <= SIZE) return src
        val ratio = SIZE.toFloat() / longest
        val out = Bitmap.createScaledBitmap(src, (src.width * ratio).toInt().coerceAtLeast(1), (src.height * ratio).toInt().coerceAtLeast(1), true)
        if (out !== src) src.recycle()
        return out
    }
}
