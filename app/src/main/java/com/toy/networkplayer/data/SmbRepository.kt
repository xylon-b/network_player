package com.toy.networkplayer.data

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import com.hierynomus.msdtyp.AccessMask
import com.hierynomus.msfscc.FileAttributes
import com.hierynomus.mssmb2.SMB2CreateDisposition
import com.hierynomus.mssmb2.SMB2ShareAccess
import com.hierynomus.security.bc.BCSecurityProvider
import com.hierynomus.smbj.SMBClient
import com.hierynomus.smbj.SmbConfig
import com.hierynomus.smbj.auth.AuthenticationContext
import com.hierynomus.smbj.connection.Connection
import com.hierynomus.smbj.session.Session
import com.hierynomus.smbj.share.DiskShare
import com.rapid7.client.dcerpc.mssrvs.ServerService
import com.rapid7.client.dcerpc.transport.SMBTransportFactories
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.util.EnumSet
import java.util.concurrent.TimeUnit

/**
 * SMB 연결을 서버별로 하나씩 재사용한다.
 * 모든 함수는 IO 스레드에서 돈다.
 */
object SmbRepository {

    private val client = SMBClient(
        SmbConfig.builder()
            .withSecurityProvider(BCSecurityProvider())
            .withTimeout(15, TimeUnit.SECONDS)
            // soTimeout(소켓 읽기 시간 제한)는 쓰지 않는다. smbj는 응답을 기다리는 스레드가 소켓을 계속 읽고 있어서,
            // 이 값을 주면 아무 요청도 없이 그만큼 조용하면(목록만 보고 있을 때 등) 시간 초과로 연결을 스스로 끊는다.
            // 그래서 몇십 초마다 연결이 끊기고 다시 로그인하는 일이 반복됐다. 응답 대기는 위의 withTimeout이 맡는다.
            .build()
    )

    private class Live(val key: ServerConfig, val connection: Connection, val session: Session) {
        val shares = mutableMapOf<String, DiskShare>()
    }

    private var live: Live? = null

    /**
     * 마지막 로그인 실패. 썸네일·목록 등 여러 곳이 동시에 연결을 요청하면 틀린 로그인이 순식간에
     * 수십 번 쌓여 윈도우가 계정을 잠근다(STATUS_ACCOUNT_LOCKED_OUT). 실패 직후 잠시는 다시 로그인하지 않고
     * 같은 오류를 돌려준다.
     */
    private var authFailure: Triple<ServerConfig, Long, Exception>? = null
    private const val AUTH_RETRY_MS = 30_000L

    /** 공유 이름과 상관없이 같은 PC/계정이면 연결을 재사용한다. */
    private fun sessionKey(server: ServerConfig) = server.copy(id = "", name = "", share = "")

    @Synchronized
    private fun session(server: ServerConfig): Session {
        live?.let {
            if (it.key == sessionKey(server) && it.connection.isConnected) return it.session
        }
        disconnectLocked()
        authFailure?.let { (key, at, error) ->
            if (key == sessionKey(server) && System.currentTimeMillis() - at < AUTH_RETRY_MS) throw error
        }
        // 사용자 이름을 비워두면 nPlayer처럼 손님(Guest) 로그인 → 익명 로그인 순서로 시도한다.
        // 윈도우는 Guest 계정이 꺼져 있는 경우가 많아서, Guest 하나만 시도하면 바로 실패했다.
        val auths = if (server.username.isBlank()) {
            listOf(AuthenticationContext.guest(), AuthenticationContext.anonymous())
        } else {
            listOf(AuthenticationContext(server.username, server.password.toCharArray(), server.domain.ifBlank { null }))
        }
        var lastError: Exception? = null
        for (auth in auths) {
            val connection = client.connect(server.host, server.port)
            try {
                val session = connection.authenticate(auth)
                live = Live(sessionKey(server), connection, session)
                authFailure = null
                return session
            } catch (e: Exception) {
                runCatching { connection.close(true) }
                lastError = e
            }
        }
        // 정말로 아이디/비밀번호가 틀린 경우만 잠시 재시도를 막는다(계정 잠김 방지).
        // 와이파이가 잠깐 끊겨 실패한 것까지 막으면 30초 동안 모든 게 "연결 실패"가 된다.
        if (lastError!!.isAuthRejected()) authFailure = Triple(sessionKey(server), System.currentTimeMillis(), lastError)
        throw lastError
    }

    @Synchronized
    private fun share(server: ServerConfig): DiskShare {
        val session = session(server)
        val shares = live!!.shares
        shares[server.share]?.let { if (it.isConnected) return it }
        val share = session.connectShare(server.share) as? DiskShare
            ?: throw java.io.IOException("'${server.share}'는 파일 공유 폴더가 아니에요")
        shares[server.share] = share
        return share
    }

    @Synchronized
    fun disconnect() = disconnectLocked()

    private fun disconnectLocked() {
        live?.let { runCatching { it.connection.close(true) } }
        live = null
    }

    /** 끊긴 연결이 아직 지금 쓰는 연결일 때만 버린다. 다른 작업이 이미 새로 붙인 연결을 또 끊지 않게. */
    @Synchronized
    private fun dropIfStill(stale: Live?) {
        if (stale != null && live === stale) disconnectLocked()
    }

    /** 연결 확인용. 실패하면 예외를 던진다. */
    suspend fun test(server: ServerConfig) = withContext(Dispatchers.IO) {
        retryOnDrop { if (server.share.isBlank()) listSharesBlocking(server) else share(server).list("") }
        Unit
    }

    /** PC가 공유 중인 폴더 이름들. C$ 같은 관리용 숨김 공유는 뺀다. */
    suspend fun listShares(server: ServerConfig): List<String> = withContext(Dispatchers.IO) {
        retryOnDrop { listSharesBlocking(server) }
    }

    /**
     * 연결이 중간에 끊겼으면(Broken pipe, 소켓 끊김) 붙잡고 있던 연결을 버리고 한 번 더 시도한다.
     * 테일스케일처럼 망이 바뀌거나 폰이 잠들었다 깨면, 죽은 연결을 계속 재사용해서
     * '다시 시도'를 눌러도 같은 오류만 나던 문제를 막는다.
     */
    private fun <T> retryOnDrop(block: () -> T): T {
        val before = synchronized(this) { live }
        return try {
            block()
        } catch (e: Exception) {
            if (!e.isConnectionDrop()) throw e
            // 썸네일·목록·재생이 동시에 같은 연결을 쓰므로, 여럿이 한꺼번에 끊김을 겪어도
            // 연결을 한 번만 새로 만들고 나머지는 그 새 연결을 같이 쓴다(서로의 새 연결을 끊으며 로그인을 반복하지 않게).
            dropIfStill(before)
            block()
        }
    }

    private fun Throwable.isConnectionDrop(): Boolean {
        var t: Throwable? = this
        while (t != null) {
            if (t is java.net.SocketException || t is java.io.EOFException ||
                t is java.net.SocketTimeoutException || t is java.util.concurrent.TimeoutException ||
                t is com.hierynomus.protocol.transport.TransportException
            ) return true
            // 서버가 오래 쉰 세션을 정리했거나(윈도우는 기본 15분) 연결이 닫힌 뒤 보낸 요청.
            if (t is com.hierynomus.mssmb2.SMBApiException &&
                t.status in setOf(
                    com.hierynomus.mserref.NtStatus.STATUS_NETWORK_SESSION_EXPIRED,
                    com.hierynomus.mserref.NtStatus.STATUS_USER_SESSION_DELETED,
                    com.hierynomus.mserref.NtStatus.STATUS_NETWORK_NAME_DELETED,
                )
            ) return true
            if (t is com.hierynomus.smbj.common.SMBRuntimeException && t.message?.contains("closed", ignoreCase = true) == true) return true
            t = t.cause
        }
        return false
    }

    /** 아이디/비밀번호가 틀렸거나 계정이 잠긴 경우. */
    private fun Throwable.isAuthRejected(): Boolean {
        var t: Throwable? = this
        while (t != null) {
            if (t is com.hierynomus.mssmb2.SMBApiException && t.status in setOf(
                    com.hierynomus.mserref.NtStatus.STATUS_LOGON_FAILURE,
                    com.hierynomus.mserref.NtStatus.STATUS_ACCOUNT_DISABLED,
                    com.hierynomus.mserref.NtStatus.STATUS_PASSWORD_EXPIRED,
                    com.hierynomus.mserref.NtStatus.STATUS_ACCESS_DENIED,
                )
            ) return true
            // STATUS_ACCOUNT_LOCKED_OUT(0xC0000234)은 smbj 목록에 없어서 숫자로 본다.
            if (t is com.hierynomus.mssmb2.SMBApiException && t.statusCode == 0xC0000234L) return true
            t = t.cause
        }
        return false
    }

    @Synchronized
    private fun listSharesBlocking(server: ServerConfig): List<String> {
        val transport = SMBTransportFactories.SRVSVC.getTransport(session(server))
        return ServerService(transport).shares0
            .map { it.netName }
            .filter { !it.endsWith("$") }
            .sortedWith(NaturalOrder)
    }

    suspend fun list(server: ServerConfig, path: String): List<SmbEntry> = withContext(Dispatchers.IO) {
        val hiddenMask = FileAttributes.FILE_ATTRIBUTE_HIDDEN.value or FileAttributes.FILE_ATTRIBUTE_SYSTEM.value
        val dirMask = FileAttributes.FILE_ATTRIBUTE_DIRECTORY.value
        retryOnDrop { share(server).list(path) }
            .asSequence()
            .filter { it.fileName != "." && it.fileName != ".." }
            .filter { it.fileAttributes and hiddenMask == 0L }
            .map {
                SmbEntry(
                    name = it.fileName,
                    path = join(path, it.fileName),
                    isDirectory = it.fileAttributes and dirMask != 0L,
                    size = it.endOfFile,
                    modified = runCatching { it.lastWriteTime.toEpochMillis() }.getOrDefault(0L),
                    created = runCatching { it.creationTime.toEpochMillis() }.getOrDefault(0L),
                )
            }
            // 이 기기에서 숨긴 폴더는 목록, 펼쳐 보기, 검색 어디에도 나오지 않게 여기서 뺀다.
            .filter { !HiddenFolders.isHidden(server, it) }
            .sortedWith(compareBy<SmbEntry> { !it.isDirectory }.thenBy(NaturalOrder) { it.name })
            .toList()
    }

    /** 읽기 전용으로 파일을 연다. 호출한 쪽에서 close 해야 한다. 블로킹 함수. */
    fun openRead(server: ServerConfig, path: String): com.hierynomus.smbj.share.File = retryOnDrop {
        share(server).openFile(
            path,
            EnumSet.of(AccessMask.GENERIC_READ),
            null,
            SMB2ShareAccess.ALL,
            SMB2CreateDisposition.FILE_OPEN,
            null,
        )
    }

    suspend fun readBytes(server: ServerConfig, path: String): ByteArray = withContext(Dispatchers.IO) {
        if (server.isLocal) return@withContext java.io.File(path).readBytes()
        retryOnDrop {
        share(server).openFile(
            path,
            EnumSet.of(AccessMask.GENERIC_READ),
            null,
            SMB2ShareAccess.ALL,
            SMB2CreateDisposition.FILE_OPEN,
            null,
        ).use { file -> file.inputStream.use { it.readBytes() } }
        }
    }

    /** 사진을 화면 크기에 맞게 줄여서 읽는다. */
    suspend fun loadBitmap(server: ServerConfig, path: String, maxSide: Int = 2560): Bitmap? {
        val bytes = readBytes(server, path)
        return withContext(Dispatchers.Default) {
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
            var sample = 1
            while (bounds.outWidth / (sample * 2) >= maxSide || bounds.outHeight / (sample * 2) >= maxSide) sample *= 2
            val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })
                ?: return@withContext null
            applyExifOrientation(bmp, bytes)
        }
    }

    /**
     * 폰으로 세로로 찍은 사진은 픽셀은 가로로 저장하고 "돌려서 보라"는 표시(EXIF)만 붙여 둔다.
     * BitmapFactory는 이 표시를 무시해서 사진이 옆으로 누워 보였다. 표시대로 돌려 준다.
     */
    private fun applyExifOrientation(bmp: Bitmap, bytes: ByteArray): Bitmap {
        val orientation = runCatching {
            android.media.ExifInterface(java.io.ByteArrayInputStream(bytes))
                .getAttributeInt(android.media.ExifInterface.TAG_ORIENTATION, android.media.ExifInterface.ORIENTATION_NORMAL)
        }.getOrDefault(android.media.ExifInterface.ORIENTATION_NORMAL)
        val m = android.graphics.Matrix()
        when (orientation) {
            android.media.ExifInterface.ORIENTATION_ROTATE_90 -> m.postRotate(90f)
            android.media.ExifInterface.ORIENTATION_ROTATE_180 -> m.postRotate(180f)
            android.media.ExifInterface.ORIENTATION_ROTATE_270 -> m.postRotate(270f)
            android.media.ExifInterface.ORIENTATION_FLIP_HORIZONTAL -> m.postScale(-1f, 1f)
            android.media.ExifInterface.ORIENTATION_FLIP_VERTICAL -> m.postScale(1f, -1f)
            android.media.ExifInterface.ORIENTATION_TRANSPOSE -> { m.postRotate(90f); m.postScale(-1f, 1f) }
            android.media.ExifInterface.ORIENTATION_TRANSVERSE -> { m.postRotate(270f); m.postScale(-1f, 1f) }
            else -> return bmp
        }
        val out = runCatching { Bitmap.createBitmap(bmp, 0, 0, bmp.width, bmp.height, m, true) }.getOrNull() ?: return bmp
        if (out !== bmp) bmp.recycle()
        return out
    }

    /** 파일이나 폴더 이름을 바꾼다. 같은 이름이 이미 있으면 실패한다. 새 경로를 돌려준다. */
    suspend fun rename(server: ServerConfig, entry: SmbEntry, newName: String): String = withContext(Dispatchers.IO) {
        val newPath = join(parent(entry.path), newName)
        // 목록을 띄워 두고 한참 있다가 바꾸면 그 사이 연결이 끊겨 있을 수 있어서, 끊김이면 새 연결로 한 번 더 한다.
        retryOnDrop {
        share(server).open(
            entry.path,
            EnumSet.of(AccessMask.DELETE, AccessMask.GENERIC_READ),
            null,
            SMB2ShareAccess.ALL,
            SMB2CreateDisposition.FILE_OPEN,
            null,
        ).use { it.rename(newPath, false) }
        }
        newPath
    }

    /** 파일을 지운다. 폴더면 안에 든 것까지 전부 지운다. */
    suspend fun delete(server: ServerConfig, entry: SmbEntry) = withContext(Dispatchers.IO) {
        retryOnDrop {
            val share = share(server)
            if (entry.isDirectory) share.rmdir(entry.path, true) else share.rm(entry.path)
        }
    }

    fun join(parent: String, name: String) = if (parent.isEmpty()) name else "$parent\\$name"

    fun parent(path: String) = path.substringBeforeLast('\\', "")
}

/** "2.mp4"가 "10.mp4"보다 앞에 오도록 숫자를 숫자로 비교한다. */
object NaturalOrder : Comparator<String> {
    // 숫자는 0~9만 숫자로 본다. 전각 숫자(１２) 등을 정규식과 다르게 판단하면 비교 규칙이 어긋나
    // "Comparison method violates its general contract" 오류로 앱이 꺼질 수 있었다.
    private val chunk = Regex("[0-9]+|[^0-9]+")

    override fun compare(a: String, b: String): Int {
        val ca = chunk.findAll(a.lowercase()).map { it.value }.toList()
        val cb = chunk.findAll(b.lowercase()).map { it.value }.toList()
        for (i in 0 until minOf(ca.size, cb.size)) {
            val x = ca[i]
            val y = cb[i]
            val r = if (x[0] in '0'..'9' && y[0] in '0'..'9') {
                val nx = x.trimStart('0')
                val ny = y.trimStart('0')
                if (nx.length != ny.length) nx.length - ny.length else nx.compareTo(ny)
            } else {
                x.compareTo(y)
            }
            if (r != 0) return r
        }
        return ca.size - cb.size
    }
}

/** 사람이 읽을 오류 문구. 메시지가 비어 있으면 원인 예외까지 따라가 본다. */
fun Throwable.describe(): String {
    var t: Throwable? = this
    while (t != null) {
        val msg = t.message
        if (!msg.isNullOrBlank()) return explain(msg)
        t = t.cause
    }
    return javaClass.simpleName
}

private fun explain(msg: String): String = when {
    "0xc0000234" in msg.lowercase() || "STATUS_ACCOUNT_LOCKED_OUT" in msg ->
        "로그인 실패가 너무 많아서 윈도우가 계정을 잠깐 잠갔어요. 10분쯤 지나면 풀려요. 다른 앱(nPlayer 등)에 예전 비밀번호가 저장돼 있지 않은지도 확인해주세요"
    "STATUS_LOGON_FAILURE" in msg || "STATUS_ACCOUNT_DISABLED" in msg ->
        "로그인을 못 했어요. 윈도우 사용자 이름과 비밀번호를 넣어주세요 (비워두면 손님 로그인을 시도하는데, PC가 막아둔 경우가 많아요)"
    "STATUS_BAD_NETWORK_NAME" in msg -> "그 공유 이름을 찾을 수 없어요. 공유 이름을 비워두고 목록에서 골라보세요"
    "STATUS_OBJECT_NAME_COLLISION" in msg -> "같은 이름이 이미 있어요"
    "STATUS_SHARING_VIOLATION" in msg -> "PC에서 이 파일을 쓰고 있어서 바꿀 수 없어요"
    "broken pipe" in msg.lowercase() || "connection reset" in msg.lowercase() ->
        "PC가 연결을 끊었어요. 윈도우 사용자 이름과 비밀번호를 넣고 다시 해보세요 (요즘 윈도우는 비밀번호 없는 접속을 바로 끊어요)"
    "STATUS_ACCESS_DENIED" in msg -> "접근 권한이 없어요. 윈도우 공유 설정에서 이 계정을 허용해주세요"
    listOf("timed out", "timeout", "failed to connect", "unreachable", "refused", "no route").any { it in msg.lowercase() } ->
        "PC에 연결할 수 없어요. 주소가 맞는지, 같은 와이파이인지 확인해주세요. 테일스케일(100.x 주소)을 쓴다면 테일스케일 앱의 '앱 분할 터널링'에서 이 앱이 빠져 있지 않은지 봐주세요 ($msg)"
    else -> msg
}
