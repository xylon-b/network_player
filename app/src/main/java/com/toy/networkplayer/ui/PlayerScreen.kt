package com.toy.networkplayer.ui

import com.toy.networkplayer.data.VideoSetting
import com.toy.networkplayer.data.VideoSettings
import com.toy.networkplayer.data.PlaybackIssues
import androidx.compose.material.icons.filled.FavoriteBorder
import androidx.compose.material.icons.filled.Favorite
import com.toy.networkplayer.data.Favorites
import android.app.Activity
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.offset
import androidx.compose.material.icons.filled.DragIndicator
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.layout.layout
import androidx.compose.ui.unit.Constraints
import android.content.Context
import android.media.AudioManager
import android.provider.Settings
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.filled.Lock
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.sp
import kotlin.math.roundToInt
import android.content.pm.ActivityInfo
import android.view.WindowManager
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Forward10
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Replay10
import androidx.compose.material.icons.filled.ScreenRotation
import androidx.compose.material.icons.filled.SkipNext
import androidx.compose.material.icons.filled.SkipPrevious
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.focusable
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEvent
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.toy.networkplayer.data.ServerConfig
import com.toy.networkplayer.data.SmbEntry
import com.toy.networkplayer.data.WatchHistory
import com.toy.networkplayer.data.LocalStreamServer
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import java.util.concurrent.Executors
import org.videolan.libvlc.LibVLC
import org.videolan.libvlc.Media
import org.videolan.libvlc.MediaPlayer
import org.videolan.libvlc.interfaces.IMedia
import org.videolan.libvlc.util.VLCVideoLayout

private const val HIDE_DELAY_MS = 3500L
private const val SKIP_MS = 10_000L

@Composable
fun PlayerScreen(
    server: ServerConfig,
    videos: List<SmbEntry>,
    start: Int,
    subtitles: List<SmbEntry>,
    onBack: () -> Unit,
) {
    // 영상이 하나도 없는 목록으로 들어오면(랜덤 목록의 영상을 다 지운 뒤 재생 등) 바로 돌아간다.
    if (videos.isEmpty()) {
        LaunchedEffect(Unit) { onBack() }
        return
    }
    val context = LocalContext.current
    val activity = context as Activity
    val view = LocalView.current
    val audio = remember { context.getSystemService(Context.AUDIO_SERVICE) as AudioManager }
    val maxVolume = remember { audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC).coerceAtLeast(1) }

    var index by remember { mutableIntStateOf(start.coerceIn(0, videos.lastIndex)) }
    var playing by remember { mutableStateOf(false) }
    var buffering by remember { mutableStateOf(true) }
    var error by remember { mutableStateOf<String?>(null) }
    var time by remember { mutableLongStateOf(0L) }
    var length by remember { mutableLongStateOf(0L) }
    var controlsVisible by remember { mutableStateOf(true) }
    var lastTouch by remember { mutableLongStateOf(System.currentTimeMillis()) }
    var dragging by remember { mutableStateOf(false) }
    var dragValue by remember { mutableFloatStateOf(0f) }
    // 0: 폰 방향 따라가기, 1: 가로 고정, 2: 세로 고정
    // 화면비·회전·화면 방향은 영상마다 따로 저장된 값으로 시작한다(없으면 원래 비율).
    val initialSetting = remember { VideoSettings.get(videos[index]) }
    var orientationMode by remember { mutableIntStateOf(initialSetting.orientation.coerceIn(0, ORIENTATIONS.lastIndex)) }

    // 제스처/옵션 상태
    var locked by remember { mutableStateOf(false) }
    var lockHintVisible by remember { mutableStateOf(false) }
    var panelOpen by remember { mutableStateOf(false) }
    var gestureSeeking by remember { mutableStateOf(false) }
    var seekBase by remember { mutableLongStateOf(0L) }
    var seekTarget by remember { mutableLongStateOf(0L) }
    var lastLiveSeek by remember { mutableLongStateOf(0L) }
    var speedIndex by remember { mutableIntStateOf(SPEEDS.indexOf(1f)) }
    var holding by remember { mutableStateOf(false) }
    var scaleIndex by remember { mutableIntStateOf(initialSetting.scale.coerceIn(0, SCALES.lastIndex)) }
    var rotation by remember { mutableIntStateOf(initialSetting.rotation) }
    var countedIndex by remember { mutableIntStateOf(-1) }
    // 재생 위치는 자주 바뀌니 화면 갱신을 일으키지 않는 보관함에 둔다.
    val lastSaved = remember { SavedPosition() }
    var videoAspect by remember { mutableFloatStateOf(16f / 9f) }
    var brightness by remember { mutableFloatStateOf(-1f) }
    // 두 손가락 확대/축소. 영상이 바뀌면 원래대로.
    var zoom by remember { mutableFloatStateOf(1f) }
    var zoomPan by remember { mutableStateOf(Offset.Zero) }
    var screenSize by remember { mutableStateOf(IntSize.Zero) }
    var volume by remember { mutableFloatStateOf(audio.getStreamVolume(AudioManager.STREAM_MUSIC).toFloat()) }
    var hud by remember { mutableStateOf<String?>(null) }
    var hudAt by remember { mutableLongStateOf(0L) }

    // --no-avcodec-corrupted: 앞 화면 정보가 없어 깨진(회색 블럭) 화면은 그리지 않고 건너뛴다(소프트웨어 디코딩).
    val libVlc = remember { LibVLC(context, arrayListOf("--network-caching=1500", "--audio-time-stretch", "--no-avcodec-corrupted")) }
    val player = remember { MediaPlayer(libVlc) }
    // 멈추기/새 영상 넣기/해제는 길게 걸릴 수 있어서 화면 스레드가 아닌 전용 스레드 하나에서 차례로 한다.
    val engine = remember { Executors.newSingleThreadExecutor { r -> Thread(r, "vlc-engine") } }
    val engineDispatcher = remember { engine.asCoroutineDispatcher() }

    val prefs = remember { context.getSharedPreferences("player", Context.MODE_PRIVATE) }
    var decoder by remember { mutableIntStateOf(prefs.getInt("decoder", DECODER_SAFE).coerceIn(0, DECODERS.lastIndex)) }
    // 영상을 다시 불러올 때(디코더 변경, 멈춤 복구) 올리는 값과 이어 볼 위치.
    var reloadKey by remember { mutableIntStateOf(0) }
    var resumeAt by remember { mutableLongStateOf(0L) }
    // 이 영상만 소프트웨어로 돌리는 중인지(하드웨어 디코딩이 실패했을 때).
    var softwareFallback by remember { mutableStateOf(false) }
    var recoveries by remember { mutableIntStateOf(0) }
    // 새 영상이 실제로 그려지기 전까지 화면을 검게 덮어 이전 영상 잔상/깨진 첫 화면을 숨긴다.
    var switching by remember { mutableStateOf(true) }
    val load = remember { PlayerLoad() }
    val focus = remember { FocusHolder() }

    // 화면 꾸미기 설정
    var hiddenItems by remember { mutableStateOf(PlayerPrefs.hiddenItems(prefs)) }
    var controlAlign by remember { mutableStateOf(PlayerPrefs.controlAlign(prefs)) }
    // TV는 리모컨이라 끌어서 옮기는 플로팅 제어버튼 대신 아래 제어바를 쓴다.
    val tv = isTv()
    val barAlign = if (tv && controlAlign == ControlAlign.FLOAT) ControlAlign.CENTER else controlAlign
    val rootFocus = remember { FocusRequester() }
    val playFocus = remember { FocusRequester() }
    var fabScale by remember { mutableFloatStateOf(PlayerPrefs.fabScale(prefs)) }
    var ctrlScale by remember { mutableFloatStateOf(PlayerPrefs.ctrlScale(prefs)) }
    var settingsOpen by remember { mutableStateOf(false) }
    var brightnessMode by remember { mutableStateOf(PlayerPrefs.brightnessMode(prefs)) }
    var fixedBrightness by remember { mutableFloatStateOf(PlayerPrefs.fixedBrightness(prefs)) }

    // 무작위 재생: 목록 순서는 그대로 두고, 다음 영상만 아직 안 본 것 중에서 무작위로 고른다.
    var shuffleOn by remember { mutableStateOf(PlayerPrefs.shufflePlay(prefs)) }
    // 무작위로 넘어온 길. '이전'은 여기서 하나씩 되돌아간다.
    val shuffleBack = remember { mutableStateListOf<Int>() }
    val shufflePlayed = remember { mutableSetOf<Int>() }

    fun touch() {
        lastTouch = System.currentTimeMillis()
        controlsVisible = true
    }

    fun showHud(text: String) {
        hud = text
        hudAt = System.currentTimeMillis()
    }

    val liked = Favorites.isFavorite(videos[index])

    // 다음/이전 영상으로 넘어가면 그 영상에 저장된 화면 설정으로 바꾼다.
    LaunchedEffect(index) {
        val s = VideoSettings.get(videos[index])
        scaleIndex = s.scale.coerceIn(0, SCALES.lastIndex)
        rotation = s.rotation
        orientationMode = s.orientation.coerceIn(0, ORIENTATIONS.lastIndex)
    }

    fun saveSetting() = VideoSettings.set(videos[index], VideoSetting(scaleIndex, rotation, orientationMode))

    fun cycleOrientation() {
        orientationMode = (orientationMode + 1) % ORIENTATIONS.size
        saveSetting()
        showHud(ORIENTATIONS[orientationMode])
        touch()
    }

    fun like() {
        val on = Favorites.toggle(server, videos[index])
        showHud(if (on) "♥ 좋아요" else "좋아요 취소")
        touch()
    }

    val hasNext = index < videos.lastIndex || (shuffleOn && videos.size > 1)
    val hasPrev = index > 0 || (shuffleOn && shuffleBack.isNotEmpty())

    fun goNext(): Boolean {
        if (shuffleOn && videos.size > 1) {
            shufflePlayed += index
            var pool = videos.indices.filter { it !in shufflePlayed }
            if (pool.isEmpty()) {
                // 한 바퀴 다 봤으면 처음부터 다시 섞는다(방금 본 것만 빼고).
                shufflePlayed.clear()
                pool = videos.indices.filter { it != index }
            }
            shuffleBack += index
            index = pool.random()
            return true
        }
        if (index < videos.lastIndex) {
            index++
            return true
        }
        return false
    }

    fun goPrev(): Boolean {
        if (shuffleOn && shuffleBack.isNotEmpty()) {
            index = shuffleBack.removeAt(shuffleBack.lastIndex)
            return true
        }
        if (index > 0) {
            index--
            return true
        }
        return false
    }

    fun toggleShuffle() {
        shuffleOn = !shuffleOn
        PlayerPrefs.setShufflePlay(prefs, shuffleOn)
        shuffleBack.clear()
        shufflePlayed.clear()
        showHud(if (shuffleOn) "무작위 재생 ON" else "무작위 재생 OFF")
        touch()
    }

    /** 이 화면의 밝기만 바꾼다. -1이면 폰 밝기를 따른다. */
    fun setWindowBrightness(v: Float) {
        brightness = v
        activity.window.attributes = activity.window.attributes.apply {
            screenBrightness = if (v < 0f) WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE else v
        }
    }

    fun clampTime(ms: Long) = if (length > 0) ms.coerceIn(0L, length) else ms.coerceAtLeast(0L)

    fun reload(atMs: Long) {
        resumeAt = atMs.coerceAtLeast(0L)
        reloadKey++
    }

    fun cycleDecoder() {
        decoder = (decoder + 1) % DECODERS.size
        prefs.edit().putInt("decoder", decoder).apply()
        softwareFallback = false
        showHud("디코더: ${DECODERS[decoder]}")
        reload(time)
        touch()
    }

    fun seekTo(ms: Long) {
        // 영상을 갈아끼우는 중에는 엔진이 잠겨 있어 화면이 멈출 수 있으니 무시한다.
        if (switching) return
        val target = clampTime(ms)
        player.setTime(target)
        time = target
    }

    fun skip(delta: Long) {
        seekTo(time + delta)
        showHud(if (delta > 0) "+${delta / 1000}초" else "${delta / 1000}초")
    }

    fun togglePlay() {
        if (player.isPlaying) player.pause() else player.play()
    }

    fun applySpeed() {
        player.setRate(if (holding) HOLD_SPEED else SPEEDS[speedIndex])
    }

    fun cycleTrack(tracks: Array<MediaPlayer.TrackDescription>?, current: Int, set: (Int) -> Unit, kind: String) {
        if (tracks.isNullOrEmpty()) {
            showHud("$kind 없음")
            return
        }
        val i = tracks.indexOfFirst { it.id == current }
        val next = tracks[(i + 1) % tracks.size]
        set(next.id)
        showHud("$kind: ${next.name}")
    }

    // 전체화면 + 화면 꺼짐 방지. 나갈 때 원래대로.
    DisposableEffect(Unit) {
        val window = activity.window
        val insets = WindowCompat.getInsetsController(window, view)
        insets.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        insets.hide(WindowInsetsCompat.Type.systemBars())
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        onDispose {
            insets.show(WindowInsetsCompat.Type.systemBars())
            window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            window.attributes = window.attributes.apply {
                screenBrightness = WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE
            }
            activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        }
    }

    // 설정한 밝기 모드에 맞춰 시작 밝기를 정한다.
    LaunchedEffect(Unit) {
        val start = PlayerPrefs.startBrightness(prefs)
        if (start > 0f) setWindowBrightness(start.coerceIn(0.01f, 1f))
    }

    LaunchedEffect(index) {
        zoom = 1f
        zoomPan = Offset.Zero
    }

    LaunchedEffect(orientationMode) {
        activity.requestedOrientation = when (orientationMode) {
            1 -> ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
            2 -> ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT
            // 들고 있는 방향 그대로. 폰의 자동 회전이 꺼져 있어도 센서를 따른다.
            else -> ActivityInfo.SCREEN_ORIENTATION_FULL_SENSOR
        }
    }

    DisposableEffect(player) {
        player.setEventListener { e ->
            when (e.type) {
                MediaPlayer.Event.MediaChanged -> {
                    // 새 영상을 넣었다는 알림. 이 뒤에 오는 알림은 새 영상의 것이라 바로 받기 시작한다.
                    // (예전엔 재생을 건 뒤에 준비 표시를 켜서, 빨리 열리는 영상의 길이·화면·오류 알림을 놓쳤다:
                    //  탐색 막대가 안 움직이거나, 오류인데 로딩만 계속 도는 문제)
                    if (load.mediaGen == load.gen) load.armed = true
                }
                MediaPlayer.Event.Playing -> {
                    playing = true
                    buffering = false
                    if (!load.armed) return@setEventListener
                    error = null
                }
                MediaPlayer.Event.Vout -> {
                    // 준비 전에 온 알림도 숫자는 남겨 둔다(감시 루프가 놓친 화면 붙음을 알아채도록).
                    load.rawVout = e.voutCount
                    if (!load.armed) return@setEventListener
                    load.voutCount = e.voutCount
                    if (e.voutCount > 0) {
                        readVideoAspect(player)?.let { videoAspect = it }
                        // 새 영상의 화면이 붙었고 시간도 흐르고 있으면 덮개를 걷는다.
                        if (load.timeSeen) switching = false
                    }
                }
                MediaPlayer.Event.Paused, MediaPlayer.Event.Stopped -> { playing = false }
                MediaPlayer.Event.TimeChanged -> {
                    // 이전 영상에서 늦게 도착한 시간은 버린다.
                    if (!load.armed) return@setEventListener
                    load.timeSeen = true
                    // 영상마다 처음 재생될 때 한 번만 시청 횟수를 올린다.
                    if (countedIndex != index) {
                        countedIndex = index
                        WatchHistory.markPlayed(server, videos[index].path)
                    }
                    // 시간만 흐르고 화면이 안 붙었으면 덮개를 그대로 둔다(이전 영상 잔상이 보이는 문제).
                    // 소리만 있는 파일은 감시 루프가 덮개를 걷는다.
                    if (load.voutCount > 0) switching = false
                    if (!dragging && !gestureSeeking) time = e.timeChanged
                    lastSaved.path = videos[index].path
                    lastSaved.positionMs = e.timeChanged
                }
                MediaPlayer.Event.LengthChanged -> {
                    if (!load.armed) return@setEventListener
                    length = e.lengthChanged
                    WatchHistory.setDuration(videos[index], e.lengthChanged)
                }
                MediaPlayer.Event.Buffering -> { buffering = e.buffering < 100f }
                MediaPlayer.Event.EndReached -> {
                    if (!load.armed) return@setEventListener
                    if (!goNext()) playing = false
                }
                MediaPlayer.Event.EncounteredError -> {
                    if (!load.armed) return@setEventListener
                    if (!softwareFallback && decoder != DECODER_SW) {
                        // 하드웨어 디코더가 못 여는 영상이면 소프트웨어로 한 번 더 시도한다.
                        softwareFallback = true
                        showHud("소프트웨어 디코딩으로 다시 시도")
                        reload(time)
                    } else {
                        error = "재생할 수 없는 파일이거나 연결이 끊겼어요"
                        buffering = false
                        switching = false
                    }
                }
                else -> Unit
            }
        }
        onDispose {
            lastSaved.path?.let { WatchHistory.setPosition(server, it, lastSaved.positionMs) }
            load.released = true
            player.setEventListener(null)
            player.detachViews()
            // 네트워크가 느리면 멈추기가 오래 걸려 뒤로 가기가 굳을 수 있어서 뒤에서 정리한다.
            engine.execute {
                player.stop()
                player.release()
                libVlc.release()
            }
            engine.shutdown()
        }
    }

    LaunchedEffect(index, reloadKey) {
        val newVideo = load.index != index
        if (newVideo) {
            // 이전 영상의 위치를 남겨 둔다(바둑판의 진행 막대용).
            lastSaved.path?.let { WatchHistory.setPosition(server, it, lastSaved.positionMs) }
            load.index = index
            resumeAt = 0L
            softwareFallback = false
            recoveries = 0
            time = 0L
            length = 0L
        }
        val gen = ++load.gen
        switching = true
        load.armed = false
        load.timeSeen = false
        load.voutCount = 0
        load.rawVout = 0
        buffering = true
        error = null
        if (newVideo && load.started) {
            // 이전 영상은 바로 멈추고, 연달아 넘기는 중이면 마지막에 고른 영상만 불러오도록 잠깐 기다린다.
            if (!engine.isShutdown) engine.execute { if (!load.released) player.stop() }
            delay(SWITCH_SETTLE_MS)
        }
        load.started = true
        val video = videos[index]
        val url = LocalStreamServer.url(server, video.path)
        val mode = if (softwareFallback) DECODER_SW else decoder
        val startAt = resumeAt
        // 같은 이름의 자막 파일(영상.smi, 영상.ko.srt 등)을 붙인다.
        val folder = video.path.substringBeforeLast(server.separator, "")
        val subs = subtitles
            // 같은 폴더에 있는 자막만(검색·펼쳐 보기에서 다른 폴더의 같은 이름 자막이 붙지 않게).
            .filter { it.path.substringBeforeLast(server.separator, "") == folder }
            .filter { it.baseName.equals(video.baseName, ignoreCase = true) || it.baseName.startsWith(video.baseName + ".", ignoreCase = true) }
            .map { LocalStreamServer.url(server, it.path) }
        // 1) 이전 영상을 완전히 멈춰 디코더와 화면을 놓아주고
        // 2) 화면을 새로 연결해 이전 영상이 붙잡던 화면을 물려받지 않게 한 뒤
        // 3) 새 영상을 넣는다. 도중에 다른 영상이 골라졌으면 남은 단계는 건너뛴다.
        withContext(NonCancellable) {
            withContext(engineDispatcher) { if (!load.released) player.stop() }
            if (load.gen != gen || load.released) return@withContext
            load.layout?.let {
                player.detachViews()
                player.attachViews(it, null, true, true)
                player.setVideoScale(MediaPlayer.ScaleType.SURFACE_FILL)
            }
            withContext(engineDispatcher) {
                if (load.gen != gen || load.released) return@withContext
                // libVLC의 SMB 모듈 대신, 앱 안의 로컬 HTTP 서버를 거쳐 smbj로 읽는다.
                load.mediaGen = gen
                val media = Media(libVlc, url)
                applyDecoder(media, mode)
                if (startAt > 0) media.addOption(":start-time=${startAt / 1000}")
                player.setMedia(media)
                media.release()
                subs.forEachIndexed { i, uri -> player.addSlave(IMedia.Slave.Type.Subtitle, uri, i == 0) }
                // 불러오는 사이에 홈으로 나갔으면 재생은 걸지 않는다(뒤에서 소리만 나던 문제). 돌아와서 재생을 누르면 된다.
                if (!load.background) player.play()
            }
            if (load.gen == gen) load.armed = true
        }
        applySpeed()
        touch()
    }

    // 소리는 나는데 화면이 굳거나, 재생 중인데 시간이 안 흐르면 그 자리에서 다시 불러온다.
    LaunchedEffect(index, reloadKey) {
        var shownBase = -1
        var shownTime = 0L
        var lastTime = -1L
        var stuckSince = 0L
        var counting = false
        var noVoutSince = 0L
        while (true) {
            delay(WATCHDOG_TICK_MS)
            // 소리는 나는데 새 영상의 화면이 끝내 안 붙는 경우(빠르게 넘길 때 생기던 잔상+소리만 재생).
            if (load.armed && load.timeSeen && playing && !buffering) {
                if (player.videoTracksCount == 0) {
                    // 소리만 있는 파일
                    if (switching) switching = false
                } else if (load.voutCount == 0 && load.rawVout > 0) {
                    // 화면 붙음 알림이 이 영상을 받을 준비가 되기 전에 와서 놓친 경우(빨리 열리는 영상).
                    // 실제로는 화면이 나오고 있으니 다시 불러오지 않고 상태만 맞춘다.
                    load.voutCount = load.rawVout
                    readVideoAspect(player)?.let { videoAspect = it }
                    switching = false
                    noVoutSince = 0L
                } else if (load.voutCount == 0) {
                    val wall = System.currentTimeMillis()
                    if (noVoutSince == 0L) {
                        noVoutSince = wall
                    } else if (wall - noVoutSince >= NO_VOUT_MS) {
                        if (recoveries < MAX_RECOVERIES) {
                            recoveries++
                            if (recoveries >= 2 && decoder != DECODER_SW) softwareFallback = true
                            showHud("화면이 안 나와서 다시 불러왔어요")
                            PlaybackIssues.record(server, videos[index], videoInfo(player))
                            reload(player.time)
                        } else {
                            error = "영상 화면을 띄우지 못했어요. 옵션에서 디코더를 바꿔 보세요"
                            PlaybackIssues.record(server, videos[index], videoInfo(player), failed = true)
                        }
                        break
                    }
                } else {
                    noVoutSince = 0L
                }
            } else {
                noVoutSince = 0L
            }
            if (switching || !playing || buffering || gestureSeeking || dragging) {
                shownBase = -1
                lastTime = -1L
                continue
            }
            val now = player.time
            val wall = System.currentTimeMillis()
            var stalled = false
            // 아직 재생 위치를 모르면(-1) 멈춤 판단을 하지 않는다. 시작 직후 멀쩡한 영상을 다시 불러오던 문제.
            if (now < 0L) {
                lastTime = -1L
                stuckSince = wall
                continue
            }
            if (lastTime < 0L) stuckSince = wall

            if (now != lastTime) {
                lastTime = now
                stuckSince = wall
            } else if (wall - stuckSince > TIME_STALL_MS) {
                stalled = true
            }

            if (player.videoTracksCount > 0) {
                val media = player.media
                val shown = try { media?.stats?.displayedPictures } finally { media?.release() }
                if (shown != null) {
                    // 화면 수 통계가 실제로 올라가는 기기에서만 화면 굳음을 판단한다.
                    if (shown > 0) counting = true
                    if (counting) {
                        if (shown != shownBase || now < shownTime) {
                            shownBase = shown
                            shownTime = now
                        } else if (now - shownTime > FRAME_STALL_MS) {
                            stalled = true
                        }
                    }
                }
            }

            if (stalled && recoveries < MAX_RECOVERIES) {
                recoveries++
                // 두 번째로 굳으면 이 영상은 소프트웨어로 돌린다.
                if (recoveries >= 2 && decoder != DECODER_SW) softwareFallback = true
                showHud("화면이 멈춰서 다시 불러왔어요")
                PlaybackIssues.record(server, videos[index], videoInfo(player))
                reload(now)
                break
            }
        }
    }

    // 소리 차례(오디오 포커스). 음악 앱과 소리가 겹치지 않게 재생할 때 차례를 받고,
    // 전화가 오거나 다른 앱이 소리를 내면 일시정지한다. 이어폰/블루투스가 빠지면 스피커로 새지 않게 멈춘다.
    DisposableEffect(Unit) {
        val focusListener = AudioManager.OnAudioFocusChangeListener { change ->
            when (change) {
                AudioManager.AUDIOFOCUS_LOSS, AudioManager.AUDIOFOCUS_LOSS_TRANSIENT -> {
                    if (player.isPlaying) player.pause()
                }
                else -> Unit
            }
        }
        val focusRequest = android.media.AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
            .setAudioAttributes(
                android.media.AudioAttributes.Builder()
                    .setUsage(android.media.AudioAttributes.USAGE_MEDIA)
                    .setContentType(android.media.AudioAttributes.CONTENT_TYPE_MOVIE)
                    .build()
            )
            .setOnAudioFocusChangeListener(focusListener)
            .build()
        focus.request = { audio.requestAudioFocus(focusRequest) }
        val noisy = object : android.content.BroadcastReceiver() {
            override fun onReceive(c: Context?, intent: android.content.Intent?) {
                if (intent?.action == AudioManager.ACTION_AUDIO_BECOMING_NOISY && player.isPlaying) player.pause()
            }
        }
        androidx.core.content.ContextCompat.registerReceiver(
            context, noisy,
            android.content.IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY),
            androidx.core.content.ContextCompat.RECEIVER_NOT_EXPORTED,
        )
        onDispose {
            focus.request = null
            runCatching { context.unregisterReceiver(noisy) }
            audio.abandonAudioFocusRequest(focusRequest)
        }
    }

    // 재생이 시작될 때마다 소리 차례를 다시 받는다(일시정지 후 다시 재생 포함).
    LaunchedEffect(playing) {
        // 통화 중처럼 차례를 못 받으면 소리가 겹치지 않게 멈춰 둔다.
        if (playing && focus.request?.invoke() == AudioManager.AUDIOFOCUS_REQUEST_FAILED) player.pause()
    }

    // 백그라운드로 가면 일시정지
    val lifecycleOwner = LocalLifecycleOwner.current
    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_STOP -> {
                    load.background = true
                    if (player.isPlaying) player.pause()
                    // 뒤에 있는 동안 앱이 정리돼도 보던 위치는 남도록 저장해 둔다.
                    lastSaved.path?.let { WatchHistory.setPosition(server, it, lastSaved.positionMs) }
                }
                Lifecycle.Event.ON_START -> {
                    load.background = false
                    // 돌아왔을 때 상태바·내비게이션바가 다시 보이는 기기가 있어 다시 숨긴다.
                    WindowCompat.getInsetsController(activity.window, view).hide(WindowInsetsCompat.Type.systemBars())
                }
                else -> Unit
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    // 재생 중에 손을 안 대면 제어바를 숨긴다. 옵션 패널이 열려 있으면 그대로 둔다.
    LaunchedEffect(controlsVisible, lastTouch, playing, dragging, panelOpen, settingsOpen) {
        if (controlsVisible && playing && !dragging && !panelOpen && !settingsOpen) {
            delay(HIDE_DELAY_MS)
            controlsVisible = false
        }
    }

    LaunchedEffect(hudAt, gestureSeeking) {
        if (!gestureSeeking && hud != null) {
            delay(900)
            hud = null
        }
    }

    LaunchedEffect(lockHintVisible) {
        if (lockHintVisible) {
            delay(HIDE_DELAY_MS)
            lockHintVisible = false
        }
    }

    val gestures = GestureCallbacks(
        onTap = {
            when {
                locked -> lockHintVisible = !lockHintVisible
                panelOpen -> panelOpen = false
                controlsVisible -> controlsVisible = false
                else -> touch()
            }
        },
        onDoubleTap = { zone ->
            when (zone) {
                TapZone.LEFT -> skip(-SKIP_MS)
                TapZone.RIGHT -> skip(SKIP_MS)
                TapZone.CENTER -> {
                    // 누르기 전 상태로 문구를 정한다(바뀐 상태가 늦게 반영돼 문구가 반대로 뜨던 문제).
                    val wasPlaying = player.isPlaying
                    togglePlay()
                    showHud(if (wasPlaying) "일시정지" else "재생")
                }
            }
        },
        onLongPress = { zone ->
            when (zone) {
                TapZone.LEFT, TapZone.RIGHT -> {
                    activity.window.decorView.performHapticFeedback(android.view.HapticFeedbackConstants.LONG_PRESS)
                    if (zone == TapZone.LEFT) {
                        if (goPrev()) showHud("⏮ 이전 영상") else showHud("첫 영상이에요")
                    } else {
                        if (goNext()) showHud(if (shuffleOn) "무작위 다음 영상 ⏭" else "다음 영상 ⏭") else showHud("마지막 영상이에요")
                    }
                }
                TapZone.CENTER -> {
                    holding = true
                    applySpeed()
                    hud = "${formatSpeed(HOLD_SPEED)} ▶▶"
                    hudAt = Long.MAX_VALUE
                }
            }
        },
        onHoldStart = {
            holding = true
            applySpeed()
            hud = "${formatSpeed(HOLD_SPEED)} ▶▶"
            hudAt = Long.MAX_VALUE
        },
        onRelease = {
            if (holding) {
                holding = false
                applySpeed()
                showHud(formatSpeed(SPEEDS[speedIndex]))
            }
        },
        onSeekStart = {
            gestureSeeking = true
            seekBase = time
            seekTarget = time
            lastLiveSeek = 0L
        },
        onSeek = { fraction ->
            seekTarget = clampTime(seekBase + (fraction * SWIPE_RANGE_MS).toLong())
            time = seekTarget
            val diff = (seekTarget - seekBase) / 1000
            hud = "${if (diff >= 0) "+" else "-"}${formatTime(kotlin.math.abs(diff) * 1000)}\n${formatTime(seekTarget)} / ${formatTime(length)}"
            // 손가락을 따라 영상도 바로 움직이도록 짧은 간격으로 실제 탐색을 건다.
            val now = System.currentTimeMillis()
            if (!switching && now - lastLiveSeek > LIVE_SEEK_INTERVAL_MS) {
                lastLiveSeek = now
                player.setTime(seekTarget, true)
            }
        },
        onSeekEnd = {
            seekTo(seekTarget)
            gestureSeeking = false
            hudAt = System.currentTimeMillis()
        },
        onVertical = { leftSide, delta ->
            if (leftSide) {
                val window = activity.window
                if (brightness < 0f) {
                    val current = window.attributes.screenBrightness
                    brightness = if (current >= 0f) current else {
                        Settings.System.getInt(context.contentResolver, Settings.System.SCREEN_BRIGHTNESS, 128) / 255f
                    }
                }
                setWindowBrightness((brightness + delta * 1.3f).coerceIn(0.01f, 1f))
                showHud("밝기 ${(brightness * 100).roundToInt()}%")
            } else {
                // 볼륨 버튼으로 바꾼 뒤 밀면 예전 값에서 시작해 소리가 확 튀었다. 실제 볼륨과 다르면 맞춰 놓고 시작한다.
                val actual = audio.getStreamVolume(AudioManager.STREAM_MUSIC)
                if (actual != volume.roundToInt()) volume = actual.toFloat()
                volume = (volume + delta * maxVolume * 1.3f).coerceIn(0f, maxVolume.toFloat())
                audio.setStreamVolume(AudioManager.STREAM_MUSIC, volume.roundToInt(), 0)
                showHud("볼륨 ${(volume / maxVolume * 100).roundToInt()}%")
            }
        },
        onVerticalEnd = {
            hudAt = System.currentTimeMillis()
            // '마지막 밝기 기억'이면 이번에 맞춘 밝기를 다음 재생에도 쓴다.
            if (brightnessMode == BrightnessMode.REMEMBER && brightness > 0f) PlayerPrefs.setLastBrightness(prefs, brightness)
        },
        onPinch = { factor, pan ->
            zoom = (zoom * factor).coerceIn(MIN_ZOOM, MAX_ZOOM)
            // 확대한 만큼만 옮길 수 있게 한다(화면 밖으로 영상이 빠지지 않게).
            val maxX = (screenSize.width * (zoom - 1f) / 2f).coerceAtLeast(0f)
            val maxY = (screenSize.height * (zoom - 1f) / 2f).coerceAtLeast(0f)
            zoomPan = Offset(
                (zoomPan.x + pan.x).coerceIn(-maxX, maxX),
                (zoomPan.y + pan.y).coerceIn(-maxY, maxY),
            )
            hud = "${(zoom * 100).roundToInt()}%"
            hudAt = Long.MAX_VALUE
        },
        onPinchEnd = {
            // 100% 근처에서 놓으면 원래 크기로 딱 맞춘다.
            if (zoom in 0.93f..1.07f) {
                zoom = 1f
                zoomPan = Offset.Zero
            }
            showHud(if (zoom == 1f) "원래 크기" else "${(zoom * 100).roundToInt()}%")
        },
    )

    // TV 리모컨: 제어바가 숨어 있을 때 좌우 = 10초 이동(꾹 누르면 30초씩), 가운데 = 재생/일시정지,
    // 위/아래/메뉴 = 제어바 열기. 제어바가 보이면 방향키는 버튼 사이를 옮겨 다닌다.
    fun onRemoteKey(e: KeyEvent): Boolean {
        if (e.type != KeyEventType.KeyDown) return false
        val repeat = e.nativeKeyEvent.repeatCount
        when (e.key) {
            Key.MediaPlayPause -> { togglePlay(); return true }
            Key.MediaPlay -> { player.play(); return true }
            Key.MediaPause -> { player.pause(); return true }
            Key.MediaNext -> { goNext(); return true }
            Key.MediaPrevious -> { goPrev(); return true }
            Key.MediaFastForward -> { skip(SKIP_MS); return true }
            Key.MediaRewind -> { skip(-SKIP_MS); return true }
        }
        if (controlsVisible || panelOpen || settingsOpen) {
            touch()
            return false
        }
        return when (e.key) {
            Key.DirectionLeft, Key.DirectionRight -> {
                val step = if (repeat >= 3) SKIP_MS * 3 else SKIP_MS
                skip(if (e.key == Key.DirectionRight) step else -step)
                true
            }
            Key.DirectionCenter, Key.Enter, Key.NumPadEnter -> {
                val wasPlaying = player.isPlaying
                togglePlay()
                showHud(if (wasPlaying) "일시정지" else "재생")
                true
            }
            Key.DirectionUp, Key.DirectionDown, Key.Menu -> { touch(); true }
            else -> false
        }
    }

    if (tv) {
        // 제어바가 뜨면 재생 버튼에, 숨으면 화면 전체에 리모컨 초점을 둔다.
        LaunchedEffect(controlsVisible) {
            delay(80)
            runCatching { if (controlsVisible) playFocus.requestFocus() else rootFocus.requestFocus() }
        }
        BackHandler(enabled = controlsVisible || panelOpen) {
            panelOpen = false
            controlsVisible = false
        }
    }

    Box(
        Modifier
            .fillMaxSize()
            .background(Color.Black)
            .onSizeChanged { screenSize = it }
            .then(
                if (tv) Modifier.onPreviewKeyEvent { onRemoteKey(it) }.focusRequester(rootFocus).focusable()
                else Modifier,
            ),
    ) {
        AndroidView(
            // 회전을 위해 TextureView를 쓰고, 화면비는 영상 상자 크기로 직접 맞춘다(엔진은 상자를 꽉 채움).
            factory = { ctx ->
                VLCVideoLayout(ctx).also {
                    load.layout = it
                    player.attachViews(it, null, true, true)
                    player.setVideoScale(MediaPlayer.ScaleType.SURFACE_FILL)
                }
            },
            modifier = Modifier
                .fillMaxSize()
                .clipToBounds()
                .graphicsLayer {
                    scaleX = zoom
                    scaleY = zoom
                    translationX = zoomPan.x
                    translationY = zoomPan.y
                }
                .videoBox(SCALES[scaleIndex], videoAspect, rotation),
        )
        if (switching) Box(Modifier.fillMaxSize().background(Color.Black))

        GestureLayer(locked = locked, callbacks = gestures)

        if (buffering && error == null && !gestureSeeking) {
            CircularProgressIndicator(Modifier.align(Alignment.Center), color = Color.White)
        }
        error?.let {
            Text(it, color = Color.White, modifier = Modifier.align(Alignment.Center).padding(24.dp))
        }
        hud?.let {
            Text(
                it,
                color = Color.White,
                fontSize = 22.sp,
                textAlign = TextAlign.Center,
                modifier = Modifier
                    .align(Alignment.Center)
                    .background(Color(0x99000000), RoundedCornerShape(16.dp))
                    .padding(horizontal = 20.dp, vertical = 12.dp),
            )
        }

        if (locked) {
            if (lockHintVisible) {
                IconButton(
                    onClick = { locked = false; lockHintVisible = false; showHud("잠금 해제"); touch() },
                    modifier = Modifier
                        .align(Alignment.CenterStart)
                        .padding(start = 32.dp)
                        .size(64.dp)
                        .background(Color(0x99000000), CircleShape),
                ) { Icon(Icons.Default.Lock, "잠금 해제", tint = Color.White, modifier = Modifier.size(32.dp)) }
            }
            return@Box
        }

        AnimatedVisibility(
            visible = controlsVisible,
            enter = fadeIn(),
            exit = fadeOut(),
            modifier = Modifier.fillMaxSize(),
        ) {
            Box(Modifier.fillMaxSize()) {
                TopBar(
                    title = videos[index].name,
                    onBack = onBack,
                    liked = liked,
                    onLike = { like() },
                    onRotate = { cycleOrientation() },
                    modifier = Modifier.align(Alignment.TopCenter),
                )
                BottomBar(
                    playing = playing,
                    time = if (dragging) dragValue.toLong() else time,
                    length = length,
                    hasPrev = hasPrev,
                    hasNext = hasNext,
                    align = barAlign,
                    playFocus = if (tv) playFocus else null,
                    onPlayPause = { togglePlay(); touch() },
                    onSkip = { delta -> seekTo(time + delta); touch() },
                    onPrev = { goPrev(); touch() },
                    onNext = { goNext(); touch() },
                    onDrag = { v ->
                        dragging = true
                        dragValue = v
                        // 끌고 있는 동안에도 영상이 따라오도록 이동시키되, 제스처 탐색처럼 간격을 둬서 연결이 쏟아지지 않게 한다.
                        val now = System.currentTimeMillis()
                        if (!switching && now - lastLiveSeek > LIVE_SEEK_INTERVAL_MS) {
                            lastLiveSeek = now
                            player.setTime(v.toLong(), true)
                        }
                        touch()
                    },
                    onDragEnd = {
                        seekTo(dragValue.toLong())
                        dragging = false
                        touch()
                    },
                    modifier = Modifier.align(Alignment.BottomCenter),
                )
                if (barAlign == ControlAlign.FLOAT) {
                    FloatingControlBar(
                        prefs = prefs,
                        playing = playing,
                        hasPrev = hasPrev,
                        hasNext = hasNext,
                        onPlayPause = { togglePlay(); touch() },
                        onSkip = { delta -> seekTo(time + delta); touch() },
                        onPrev = { goPrev(); touch() },
                        onNext = { goNext(); touch() },
                        onMoved = { touch() },
                        scale = ctrlScale,
                    )
                }
            }
        }

        FloatingOptions(
            scale = fabScale,
            visible = controlsVisible,
            open = panelOpen,
            onOpenChange = { panelOpen = it; touch() },
            actions = FloatingActions(
                playing = playing,
                speedLabel = formatSpeed(SPEEDS[speedIndex]),
                scaleLabel = SCALES[scaleIndex].label,
                onPlayPause = { togglePlay(); touch() },
                onBack10 = { skip(-SKIP_MS); touch() },
                onForward10 = { skip(SKIP_MS); touch() },
                onSpeed = {
                    speedIndex = (speedIndex + 1) % SPEEDS.size
                    applySpeed()
                    showHud(formatSpeed(SPEEDS[speedIndex]))
                    touch()
                },
                onScale = {
                    scaleIndex = (scaleIndex + 1) % SCALES.size
                    saveSetting()
                    showHud(SCALES[scaleIndex].label)
                    touch()
                },
                onSubtitle = {
                    cycleTrack(player.spuTracks, player.spuTrack, { player.setSpuTrack(it) }, "자막")
                    touch()
                },
                onAudio = {
                    cycleTrack(player.audioTracks, player.audioTrack, { player.setAudioTrack(it) }, "음성")
                    touch()
                },
                onRotate = {
                    rotation = (rotation + 90) % 360
                    saveSetting()
                    showHud("영상 회전 ${rotation}°")
                    touch()
                },
                onLock = {
                    locked = true
                    panelOpen = false
                    controlsVisible = false
                    showHud("화면 잠금")
                },
                liked = liked,
                onLike = { like() },
                orientationLabel = ORIENTATIONS[orientationMode],
                onOrientation = { cycleOrientation() },
                decoderLabel = if (softwareFallback) "SW(자동)" else DECODERS_SHORT[decoder],
                onDecoder = { cycleDecoder() },
                shuffleOn = shuffleOn,
                onShuffle = { toggleShuffle() },
                hidden = hiddenItems,
                onSettings = { panelOpen = false; settingsOpen = true; touch() },
            ),
        )

        if (settingsOpen) {
            PlayerSettingsDialog(
                align = controlAlign,
                onAlign = { controlAlign = it; PlayerPrefs.setControlAlign(prefs, it) },
                hidden = hiddenItems,
                onHiddenChange = { hiddenItems = it; PlayerPrefs.setHiddenItems(prefs, it) },
                brightnessMode = brightnessMode,
                onBrightnessMode = { m ->
                    brightnessMode = m
                    PlayerPrefs.setBrightnessMode(prefs, m)
                    when (m) {
                        BrightnessMode.FIXED -> setWindowBrightness(fixedBrightness)
                        BrightnessMode.SYSTEM -> setWindowBrightness(-1f)
                        BrightnessMode.REMEMBER -> if (brightness > 0f) PlayerPrefs.setLastBrightness(prefs, brightness)
                    }
                },
                fixedBrightness = fixedBrightness,
                onFixedBrightness = { v ->
                    fixedBrightness = v
                    PlayerPrefs.setFixedBrightness(prefs, v)
                    setWindowBrightness(v)
                },
                fabScale = fabScale,
                onFabScale = { fabScale = it; PlayerPrefs.setFabScale(prefs, it) },
                ctrlScale = ctrlScale,
                onCtrlScale = { ctrlScale = it; PlayerPrefs.setCtrlScale(prefs, it) },
                onDismiss = { settingsOpen = false; touch() },
            )
        }
    }
}

private val ORIENTATIONS = listOf("자동 회전", "가로 고정", "세로 고정")
private val SPEEDS = listOf(0.5f, 0.75f, 1f, 1.25f, 1.5f, 1.75f, 2f)
private const val HOLD_SPEED = 2f
private const val SWIPE_RANGE_MS = 120_000L
// 너무 잦은 탐색은 스트림 연결을 계속 끊었다 다시 열게 해서 멈춤의 원인이 된다.
private const val LIVE_SEEK_INTERVAL_MS = 150L
private const val WATCHDOG_TICK_MS = 1500L
private const val TIME_STALL_MS = 8000L
private const val FRAME_STALL_MS = 4000L
private const val MAX_RECOVERIES = 3
// 시간은 흐르는데 영상 화면이 이만큼 안 붙으면 다시 불러온다.
private const val NO_VOUT_MS = 2500L
// 다음/이전을 연달아 누를 때 중간 영상들은 열지 않고 건너뛰기 위한 대기 시간.
private const val SWITCH_SETTLE_MS = 300L
private const val MIN_ZOOM = 0.5f
private const val MAX_ZOOM = 4f

private const val DECODER_SAFE = 0
private const val DECODER_FAST = 1
private const val DECODER_SW = 2
private val DECODERS = listOf("하드웨어(안정)", "하드웨어(빠름)", "소프트웨어")
private val DECODERS_SHORT = listOf("HW 안정", "HW 빠름", "SW")

/**
 * 디코더 방식.
 * 안정: 하드웨어로 풀되 화면에 직접 그리지 않고 한 번 거쳐 그린다. TextureView에서 녹색/검은 번쩍임이 줄어든다.
 * 빠름: 하드웨어가 화면에 바로 그린다(배터리 유리, 일부 기기에서 깨짐).
 * 소프트웨어: CPU로 푼다. 가장 호환성이 좋지만 고해상도는 버거울 수 있다.
 */
private fun applyDecoder(media: Media, mode: Int) {
    when (mode) {
        DECODER_SAFE -> {
            media.setHWDecoderEnabled(true, false)
            media.addOption(":no-mediacodec-dr")
            media.addOption(":no-omxil-dr")
        }
        DECODER_FAST -> media.setHWDecoderEnabled(true, false)
        else -> media.setHWDecoderEnabled(false, false)
    }
}

private class PlayerLoad {
    var index = -1
    var started = false
    /** 영상을 넣을 때마다 올라가는 번호. 늦게 끝난 이전 요청이 새 요청을 덮지 않게 한다. */
    @Volatile var gen = 0
    /** 지금 넣은 영상의 이벤트만 받는 중인지. 그 전에 온 이벤트는 이전 영상의 것이다. */
    var armed = false
    var timeSeen = false
    var voutCount = 0
    /** 마지막으로 setMedia 한 요청 번호. */
    @Volatile var mediaGen = -1
    /** 앱이 뒤로 가 있는 동안 true. */
    @Volatile var background = false
    /** 준비 여부와 상관없이 마지막으로 받은 화면 수. */
    @Volatile var rawVout = 0
    @Volatile var released = false
    var layout: VLCVideoLayout? = null
}

private class FocusHolder {
    var request: (() -> Int)? = null
}

private class SavedPosition {
    var path: String? = null
    var positionMs = 0L
}

private enum class FitMode { FIT, COVER, STRETCH }

/** 화면비 옵션. ratio가 null이면 영상 원래 비율을 쓴다. */
private class AspectOption(val label: String, val mode: FitMode, val ratio: Float?)

private val SCALES = listOf(
    AspectOption("원래 비율", FitMode.FIT, null),
    AspectOption("꽉 차게", FitMode.COVER, null),
    AspectOption("늘이기", FitMode.STRETCH, null),
    AspectOption("16:9", FitMode.FIT, 16f / 9f),
    AspectOption("9:16", FitMode.FIT, 9f / 16f),
    AspectOption("4:3", FitMode.FIT, 4f / 3f),
    AspectOption("1:1", FitMode.FIT, 1f),
)

/** 다시 인코딩 목록에 남길 영상 정보(코덱, 해상도, 프레임). 모르면 빈 문자열. */
private fun videoInfo(player: MediaPlayer): String = runCatching {
    val t = player.currentVideoTrack ?: return@runCatching ""
    val fps = if (t.frameRateDen > 0) "%.2ffps".format(t.frameRateNum.toFloat() / t.frameRateDen) else ""
    listOf(t.codec ?: "", if (t.width > 0) "${t.width}x${t.height}" else "", fps).filter { it.isNotBlank() }.joinToString(" · ")
}.getOrDefault("")

/** 영상 트랙의 표시 비율. 휴대폰 세로 영상처럼 회전 정보가 있으면 가로세로를 바꾼다. */
private fun readVideoAspect(player: MediaPlayer): Float? {
    val t = player.currentVideoTrack ?: return null
    if (t.width <= 0 || t.height <= 0) return null
    val sar = if (t.sarNum > 0 && t.sarDen > 0) t.sarNum.toFloat() / t.sarDen else 1f
    val aspect = t.width * sar / t.height
    val sideways = t.orientation == IMedia.VideoTrack.Orientation.LeftBottom ||
        t.orientation == IMedia.VideoTrack.Orientation.RightTop ||
        t.orientation == IMedia.VideoTrack.Orientation.LeftTop ||
        t.orientation == IMedia.VideoTrack.Orientation.RightBottom
    return if (sideways) 1f / aspect else aspect
}

/**
 * 영상 상자를 화면비 옵션과 회전(0/90/180/270)에 맞춰 배치한다.
 * 90/270도일 때는 가로세로를 바꿔 잰 뒤 돌려서 화면 가운데 놓는다.
 */
private fun Modifier.videoBox(option: AspectOption, videoAspect: Float, rotation: Int) = layout { measurable, constraints ->
    val w = constraints.maxWidth.toFloat()
    val h = constraints.maxHeight.toFloat()
    val sideways = rotation % 180 != 0
    val aspect = option.ratio ?: videoAspect
    // 돌린 뒤 화면에 보이는 비율
    val shown = if (sideways) 1f / aspect else aspect
    val (bw, bh) = when (option.mode) {
        FitMode.STRETCH -> w to h
        FitMode.FIT -> if (w / h > shown) h * shown to h else w to w / shown
        FitMode.COVER -> if (w / h > shown) w to w / shown else h * shown to h
    }
    val cw = (if (sideways) bh else bw).roundToInt().coerceAtLeast(1)
    val ch = (if (sideways) bw else bh).roundToInt().coerceAtLeast(1)
    val placeable = measurable.measure(Constraints.fixed(cw, ch))
    layout(constraints.maxWidth, constraints.maxHeight) {
        placeable.placeWithLayer(
            ((w - cw) / 2).roundToInt(),
            ((h - ch) / 2).roundToInt(),
        ) { rotationZ = rotation.toFloat() }
    }
}

private fun formatSpeed(rate: Float) = if (rate % 1f == 0f) "${rate.toInt()}.0배속" else "${rate}배속"

@Composable
private fun TopBar(
    title: String,
    onBack: () -> Unit,
    liked: Boolean,
    onLike: () -> Unit,
    onRotate: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Row(
        modifier
            .fillMaxWidth()
            .background(Brush.verticalGradient(listOf(Color(0xAA000000), Color.Transparent)))
            .statusBarsPadding()
            .padding(horizontal = 4.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "뒤로", tint = Color.White) }
        Text(title, color = Color.White, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        IconButton(onClick = onLike) {
            Icon(
                if (liked) Icons.Default.Favorite else Icons.Default.FavoriteBorder,
                "좋아요",
                tint = if (liked) HEART else Color.White,
            )
        }
        IconButton(onClick = onRotate) { Icon(Icons.Default.ScreenRotation, "화면 방향", tint = Color.White) }
    }
}

@Composable
private fun BottomBar(
    playing: Boolean,
    time: Long,
    length: Long,
    hasPrev: Boolean,
    hasNext: Boolean,
    align: ControlAlign,
    onPlayPause: () -> Unit,
    onSkip: (Long) -> Unit,
    onPrev: () -> Unit,
    onNext: () -> Unit,
    onDrag: (Float) -> Unit,
    onDragEnd: () -> Unit,
    modifier: Modifier = Modifier,
    playFocus: FocusRequester? = null,
) {
    Column(
        modifier
            .fillMaxWidth()
            .background(Brush.verticalGradient(listOf(Color.Transparent, Color(0xCC000000))))
            .navigationBarsPadding()
            .padding(horizontal = 16.dp, vertical = 8.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(formatTime(time), color = Color.White)
            Slider(
                value = time.toFloat().coerceIn(0f, length.toFloat().coerceAtLeast(1f)),
                onValueChange = onDrag,
                onValueChangeFinished = onDragEnd,
                valueRange = 0f..length.toFloat().coerceAtLeast(1f),
                enabled = length > 0,
                colors = SliderDefaults.colors(
                    thumbColor = Color.White,
                    activeTrackColor = Color.White,
                    inactiveTrackColor = Color(0x55FFFFFF),
                ),
                modifier = Modifier.weight(1f).padding(horizontal = 12.dp),
            )
            Text(formatTime(length), color = Color.White)
        }
        // 플로팅이면 버튼은 따로 떠 있고, 여기엔 탐색 막대만 남긴다.
        if (align != ControlAlign.FLOAT) {
            Row(
                Modifier.fillMaxWidth(),
                horizontalArrangement = when (align) {
                    ControlAlign.START -> Arrangement.Start
                    ControlAlign.END -> Arrangement.End
                    else -> Arrangement.Center
                },
                verticalAlignment = Alignment.CenterVertically,
            ) {
                ControlButtons(playing, hasPrev, hasNext, onPlayPause, onSkip, onPrev, onNext, playFocus = playFocus)
            }
        }
    }
}

@Composable
private fun ControlButtons(
    playing: Boolean,
    hasPrev: Boolean,
    hasNext: Boolean,
    onPlayPause: () -> Unit,
    onSkip: (Long) -> Unit,
    onPrev: () -> Unit,
    onNext: () -> Unit,
    gap: Dp = 12.dp,
    playFocus: FocusRequester? = null,
) {
    IconButton(onClick = onPrev, enabled = hasPrev, modifier = Modifier.tvFocus()) { Icon(Icons.Default.SkipPrevious, "이전", tint = barTint(hasPrev)) }
    Spacer(Modifier.width(gap))
    IconButton(onClick = { onSkip(-SKIP_MS) }, modifier = Modifier.tvFocus()) { Icon(Icons.Default.Replay10, "10초 뒤로", tint = Color.White) }
    Spacer(Modifier.width(gap))
    IconButton(
        onClick = onPlayPause,
        modifier = Modifier.size(56.dp).then(if (playFocus != null) Modifier.focusRequester(playFocus) else Modifier).tvFocus(),
    ) {
        Icon(
            if (playing) Icons.Default.Pause else Icons.Default.PlayArrow,
            if (playing) "일시정지" else "재생",
            tint = Color.White,
            modifier = Modifier.size(44.dp),
        )
    }
    Spacer(Modifier.width(gap))
    IconButton(onClick = { onSkip(SKIP_MS) }, modifier = Modifier.tvFocus()) { Icon(Icons.Default.Forward10, "10초 앞으로", tint = Color.White) }
    Spacer(Modifier.width(gap))
    IconButton(onClick = onNext, enabled = hasNext, modifier = Modifier.tvFocus()) { Icon(Icons.Default.SkipNext, "다음", tint = barTint(hasNext)) }
}

/**
 * 화면 위에 떠 있는 제어버튼. 왼쪽 손잡이를 끌어 옮기고, 위치는 화면 비율로 저장한다.
 */
@Composable
private fun FloatingControlBar(
    prefs: android.content.SharedPreferences,
    playing: Boolean,
    hasPrev: Boolean,
    hasNext: Boolean,
    onPlayPause: () -> Unit,
    onSkip: (Long) -> Unit,
    onPrev: () -> Unit,
    onNext: () -> Unit,
    onMoved: () -> Unit,
    scale: Float,
) {
    // 기본은 화면 아래쪽 가운데(탐색 막대 바로 위).
    var fx by remember { mutableFloatStateOf(prefs.getFloat("ctrl_x", 0.5f)) }
    var fy by remember { mutableFloatStateOf(prefs.getFloat("ctrl_y", 0.72f)) }
    var barSize by remember { mutableStateOf(IntSize.Zero) }
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val w = constraints.maxWidth.toFloat()
        val h = constraints.maxHeight.toFloat()
        val x = (fx * w - barSize.width / 2f).coerceIn(0f, (w - barSize.width).coerceAtLeast(0f))
        val y = (fy * h - barSize.height / 2f).coerceIn(0f, (h - barSize.height).coerceAtLeast(0f))
        Row(
            Modifier
                .offset { IntOffset(x.roundToInt(), y.roundToInt()) }
                .onSizeChanged { barSize = it }
                .background(Color(0xCC202020), RoundedCornerShape(10.dp * scale))
                .border(1.dp, Color(0x55FFFFFF), RoundedCornerShape(10.dp * scale))
                .padding(horizontal = 2.dp * scale, vertical = 2.dp * scale),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                Icons.Default.DragIndicator,
                "옮기기",
                tint = Color(0xAAFFFFFF),
                modifier = Modifier
                    .size(34.dp * scale)
                    .pointerInput(w, h) {
                        detectDragGestures(
                            onDragEnd = { prefs.edit().putFloat("ctrl_x", fx).putFloat("ctrl_y", fy).apply() },
                        ) { change, amount ->
                            change.consume()
                            if (w <= 0f || h <= 0f) return@detectDragGestures
                            fx = (fx + amount.x / w).coerceIn(0f, 1f)
                            fy = (fy + amount.y / h).coerceIn(0f, 1f)
                            onMoved()
                        }
                    }
                    .padding(7.dp * scale),
            )
            SmallButton(Icons.Default.SkipPrevious, "이전", scale, hasPrev, onClick = onPrev)
            SmallButton(Icons.Default.Replay10, "10초 뒤로", scale) { onSkip(-SKIP_MS) }
            SmallButton(if (playing) Icons.Default.Pause else Icons.Default.PlayArrow, if (playing) "일시정지" else "재생", scale, big = true, onClick = onPlayPause)
            SmallButton(Icons.Default.Forward10, "10초 앞으로", scale) { onSkip(SKIP_MS) }
            SmallButton(Icons.Default.SkipNext, "다음", scale, hasNext, onClick = onNext)
        }
    }
}

/** 플로팅 제어버튼용 작은 버튼. scale에 따라 칸과 아이콘 크기가 같이 바뀐다. */
@Composable
private fun SmallButton(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    scale: Float,
    enabled: Boolean = true,
    big: Boolean = false,
    onClick: () -> Unit,
) {
    Box(
        Modifier
            .size(width = (if (big) 44.dp else 38.dp) * scale, height = 40.dp * scale)
            .clickable(enabled = enabled, onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Icon(icon, label, tint = barTint(enabled), modifier = Modifier.size((if (big) 32.dp else 24.dp) * scale))
    }
}

private fun barTint(enabled: Boolean) = if (enabled) Color.White else Color(0x55FFFFFF)

fun formatTime(ms: Long): String {
    val total = (ms / 1000).coerceAtLeast(0)
    val h = total / 3600
    val m = (total % 3600) / 60
    val s = total % 60
    return if (h > 0) "%d:%02d:%02d".format(h, m, s) else "%02d:%02d".format(m, s)
}
