package com.toy.networkplayer.data

import android.content.Context
import android.content.Intent
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import com.hierynomus.mssmb2.messages.SMB2ReadResponse
import com.hierynomus.smbj.share.SmbPipelinedRead
import java.io.File
import java.util.concurrent.Future
import java.io.FileOutputStream
import java.io.IOException
import java.util.concurrent.atomic.AtomicLong
import kotlin.coroutines.cancellation.CancellationException

enum class DownloadStatus { QUEUED, RUNNING, DONE, FAILED, CANCELED }

data class DownloadTask(
    val id: Long,
    val name: String,
    /** 어느 PC에서 받았는지 보여주기용. */
    val source: String,
    val total: Long,
    val done: Long = 0L,
    val status: DownloadStatus = DownloadStatus.QUEUED,
    val error: String? = null,
    /** 받은 파일(또는 받는 중인 파일)의 최종 경로. */
    val dest: String = "",
    /** 초당 바이트. 받는 중일 때만. */
    val speed: Long = 0L,
) {
    val active get() = status == DownloadStatus.QUEUED || status == DownloadStatus.RUNNING
    val progress: Float get() = if (total <= 0) 0f else (done.toFloat() / total).coerceIn(0f, 1f)
}

/**
 * 공유폴더 → 휴대폰 다운로드 대기열. 한 번에 하나씩 받는다.
 * 받는 동안은 [DownloadService]가 알림을 띄워 앱이 뒤로 가도 멈추지 않게 붙잡아 둔다.
 * 받는 중에는 "이름.part"로 쓰다가 다 받으면 원래 이름으로 바꾼다.
 */
object Downloads {
    private data class Request(val id: Long, val server: ServerConfig, val path: String, val dir: File)

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val queue = Channel<Request>(Channel.UNLIMITED)
    private val nextId = AtomicLong(1)
    private val _tasks = MutableStateFlow<List<DownloadTask>>(emptyList())
    val tasks: StateFlow<List<DownloadTask>> = _tasks

    @Volatile private var current: kotlinx.coroutines.Job? = null
    @Volatile private var currentId = 0L
    private var worker: kotlinx.coroutines.Job? = null

    /** 한꺼번에 미리 요청해 둘 데이터 양. */
    private const val PIPELINE_BYTES = 8 * 1024 * 1024
    private const val READ_TIMEOUT_MS = 60_000L
    private const val MAX_DEPTH = 32

    /**
     * 파일이나 폴더를 대기열에 넣는다. 폴더면 안에 든 파일을 폴더 구조 그대로 받는다.
     * 넣은 파일 수를 돌려준다.
     */
    suspend fun enqueue(context: Context, server: ServerConfig, entry: SmbEntry): Int {
        val base = AppSettings.downloadDir(context)
        val jobs = mutableListOf<Pair<Request, DownloadTask>>()
        withContext(Dispatchers.IO) {
            fun add(e: SmbEntry, dir: File) {
                val id = nextId.getAndIncrement()
                jobs += Request(id, server, e.path, dir) to DownloadTask(id, e.name, server.displayName, e.size, dest = File(dir, e.name).absolutePath)
            }
            if (entry.isDirectory) {
                // 공유폴더 안의 바로가기(정션)가 자기 위 폴더를 가리키면 끝없이 들어가므로 깊이를 제한한다.
                suspend fun walk(folder: SmbEntry, dir: File, depth: Int = 0) {
                    if (depth > MAX_DEPTH) return
                    SmbRepository.list(server, folder.path).forEach { child ->
                        if (child.isDirectory) walk(child, File(dir, child.name), depth + 1) else add(child, dir)
                    }
                }
                walk(entry, File(base, entry.name))
            } else {
                add(entry, base)
            }
        }
        if (jobs.isEmpty()) return 0
        _tasks.update { it + jobs.map { j -> j.second } }
        ensureWorker()
        jobs.forEach { retryInfo[it.first.id] = it.first; queue.trySend(it.first) }
        startService(context)
        return jobs.size
    }

    /** 화면을 벗어나도 폴더 훑기가 끊기지 않도록 앱 쪽에서 대기열에 넣고, 결과를 짧은 안내로 알려준다. */
    fun start(context: Context, server: ServerConfig, entries: List<SmbEntry>) {
        if (entries.isEmpty()) return
        val app = context.applicationContext
        if (entries.any { it.isDirectory }) android.widget.Toast.makeText(app, "폴더 안의 파일을 확인하는 중…", android.widget.Toast.LENGTH_SHORT).show()
        scope.launch {
            var added = 0
            var error: Throwable? = null
            entries.forEach { e ->
                runCatching { enqueue(app, server, e) }.onSuccess { added += it }.onFailure { error = it }
            }
            withContext(Dispatchers.Main) {
                val msg = when {
                    added == 0 && error != null -> "다운로드를 시작하지 못했어요: ${error!!.describe()}"
                    added == 0 -> "받을 파일이 없어요"
                    added == 1 -> "다운로드를 시작해요"
                    else -> "${added}개 파일을 받기 시작해요"
                }
                android.widget.Toast.makeText(app, msg, android.widget.Toast.LENGTH_SHORT).show()
            }
        }
    }

    /**
     * 알림 서비스를 띄운다. 폴더를 훑는 사이에 홈으로 나가 있으면 안드로이드 12부터는 띄울 수 없어 예외가 난다.
     * 그래도 다운로드는 이미 대기열에 들어가 있으니 "시작 못 함"으로 안내하지 않고 그대로 받는다.
     */
    private fun startService(context: Context) {
        runCatching { ContextCompat.startForegroundService(context, Intent(context, DownloadService::class.java)) }
            .onFailure { android.util.Log.w("Downloads", "could not start download service", it) }
    }

    fun cancel(id: Long) {
        if (currentId == id) current?.cancel()
        set(id) { if (it.active) it.copy(status = DownloadStatus.CANCELED, speed = 0) else it }
    }

    fun cancelAll() {
        _tasks.value.filter { it.active }.forEach { cancel(it.id) }
    }

    /** 끝난 것(완료/실패/취소)을 목록에서 치운다. */
    fun clearFinished() {
        _tasks.update { list -> list.filter { it.active } }
        // 다시 받기용으로 들고 있던 요청(PC 로그인 정보 포함)도 같이 버린다.
        val keep = _tasks.value.map { it.id }.toSet()
        retryInfo.keys.retainAll(keep)
    }

    /** 실패하거나 취소한 것을 다시 받는다. */
    fun retry(context: Context, id: Long) {
        val t = _tasks.value.firstOrNull { it.id == id } ?: return
        val job = retryInfo[id] ?: return
        set(id) { it.copy(status = DownloadStatus.QUEUED, done = 0, error = null, dest = File(job.dir, t.name).absolutePath) }
        ensureWorker()
        queue.trySend(job)
        startService(context)
    }

    private val retryInfo = java.util.concurrent.ConcurrentHashMap<Long, Request>()

    @Synchronized
    private fun ensureWorker() {
        if (worker?.isActive == true) return
        worker = scope.launch {
            for (job in queue) {
                val task = _tasks.value.firstOrNull { it.id == job.id } ?: continue
                if (task.status != DownloadStatus.QUEUED) continue
                // 시작 전에 current를 먼저 걸어 둬야, 그 사이에 누른 취소가 빠지지 않는다.
                val j = launch(start = kotlinx.coroutines.CoroutineStart.LAZY) { run(job, task) }
                current = j
                currentId = job.id
                // 막 꺼내는 사이 취소됐으면 시작하지 않는다.
                if (_tasks.value.firstOrNull { it.id == job.id }?.status != DownloadStatus.QUEUED) {
                    j.cancel()
                } else {
                    j.start()
                }
                j.join()
                current = null
                currentId = 0
            }
        }
    }

    /** 아직 이 실행이 맡고 있는(받는 중) 항목일 때만 바꾼다. 취소 후 곧바로 '다시 받기'를 누른 경우를 덮어쓰지 않게. */
    private fun setIfRunning(id: Long, change: (DownloadTask) -> DownloadTask) {
        set(id) { if (it.status == DownloadStatus.RUNNING) change(it) else it }
    }

    private fun set(id: Long, change: (DownloadTask) -> DownloadTask) {
        _tasks.update { list -> list.map { if (it.id == id) change(it) else it } }
    }

    /**
     * 읽기 응답을 기다리되 1초마다 취소를 확인한다. 한 번에 60초를 붙잡고 있으면 연결이 멈췄을 때 취소가 한참 안 먹었다.
     * 취소되면 미리 보내 둔 나머지 읽기 요청도 거둔다.
     */
    private suspend fun awaitCancellable(
        future: Future<SMB2ReadResponse>,
        pending: ArrayDeque<Triple<Long, Int, Future<SMB2ReadResponse>>>,
    ): ByteArray {
        var waited = 0L
        while (true) {
            try {
                kotlin.coroutines.coroutineContext.ensureActive()
            } catch (e: CancellationException) {
                future.cancel(true)
                pending.forEach { it.third.cancel(true) }
                throw e
            }
            try {
                return SmbPipelinedRead.await(future, 1000L)
            } catch (e: java.util.concurrent.TimeoutException) {
                waited += 1000L
                if (waited >= READ_TIMEOUT_MS) throw IOException("PC가 응답하지 않아요")
            }
        }
    }

    private suspend fun run(job: Request, task: DownloadTask) {
        set(job.id) { if (it.status == DownloadStatus.QUEUED) it.copy(status = DownloadStatus.RUNNING) else it }
        if (_tasks.value.firstOrNull { it.id == job.id }?.status != DownloadStatus.RUNNING) return
        var part: File? = null
        try {
            if (!job.dir.exists() && !job.dir.mkdirs()) throw IOException("저장 폴더를 만들 수 없어요 (${job.dir.absolutePath})")
            val target = LocalFiles.uniqueFile(job.dir, task.name)
            val tmp = File(target.path + ".part")
            part = tmp
            set(job.id) { it.copy(dest = target.absolutePath) }
            SmbRepository.openRead(job.server, job.path).use { file ->
                val size = file.fileInformation.standardInformation.endOfFile
                // 읽기 요청을 여러 개 미리 보내 두고(파이프라인) 도착한 순서대로 쓴다.
                // 요청 하나씩 기다리면 왕복 시간 동안 네트워크가 놀아서 속도가 절반 가까이 떨어진다.
                val chunk = SmbPipelinedRead.chunkSize(file).coerceIn(64 * 1024, 8 * 1024 * 1024)
                val depth = (PIPELINE_BYTES / chunk).coerceIn(2, 16)
                val pending = ArrayDeque<Triple<Long, Int, Future<SMB2ReadResponse>>>()
                var next = 0L
                fun fill() {
                    while (pending.size < depth && next < size) {
                        val len = minOf(chunk.toLong(), size - next).toInt()
                        pending.addLast(Triple(next, len, SmbPipelinedRead.request(file, next, len)))
                        next += len
                    }
                }
                var pos = 0L
                var lastUi = 0L
                var speedFrom = System.currentTimeMillis()
                var speedBytes = 0L
                var speed = 0L
                FileOutputStream(tmp).use { out ->
                    fill()
                    while (pending.isNotEmpty()) {
                        kotlin.coroutines.coroutineContext.ensureActive()
                        val (offset, len, future) = pending.removeFirst()
                        val data = awaitCancellable(future, pending)
                        if (data.isEmpty()) break
                        out.write(data)
                        var got = data.size
                        // 드물게 서버가 요청보다 적게 보내면 모자란 만큼 바로 이어서 읽는다.
                        if (got < len) {
                            val rest = ByteArray(len - got)
                            while (got < len) {
                                val n = file.read(rest, offset + got, 0, len - got)
                                if (n <= 0) break
                                out.write(rest, 0, n)
                                got += n
                            }
                        }
                        pos += got
                        speedBytes += got
                        fill()
                        val now = System.currentTimeMillis()
                        if (now - speedFrom >= 1000) {
                            speed = speedBytes * 1000 / (now - speedFrom)
                            speedFrom = now
                            speedBytes = 0
                        }
                        if (now - lastUi >= 300) {
                            lastUi = now
                            val p = pos
                            val sp = speed
                            setIfRunning(job.id) { it.copy(done = p, total = size, speed = sp) }
                        }
                        if (got < len) break
                    }
                }
                if (pos < size) throw IOException("파일을 끝까지 받지 못했어요")
            }
            if (!tmp.renameTo(target)) throw IOException("받은 파일을 저장하지 못했어요")
            part = null
            LocalFiles.scan(target)
            setIfRunning(job.id) { it.copy(status = DownloadStatus.DONE, done = it.total, speed = 0) }
        } catch (e: CancellationException) {
            setIfRunning(job.id) { it.copy(status = DownloadStatus.CANCELED, speed = 0) }
        } catch (e: Throwable) {
            setIfRunning(job.id) { it.copy(status = DownloadStatus.FAILED, error = e.describe(), speed = 0) }
        } finally {
            part?.delete()
        }
    }
}
