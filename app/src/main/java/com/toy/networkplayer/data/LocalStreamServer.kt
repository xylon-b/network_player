package com.toy.networkplayer.data

import android.net.Uri
import android.util.Log
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.InputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketException
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors

/**
 * 공유폴더 파일을 휴대폰 안(127.0.0.1)의 작은 HTTP 서버로 다시 내보낸다.
 * 재생 엔진은 http 주소만 열면 되고, SMB 접속과 로그인은 이미 검증된 smbj가 맡는다.
 * Range 요청을 지원해서 탐색(seek)도 된다.
 */
object LocalStreamServer {
    private const val TAG = "LocalStream"
    private const val CHUNK = 512 * 1024

    private val servers = ConcurrentHashMap<String, ServerConfig>()
    private val pool = Executors.newCachedThreadPool()
    @Volatile private var socket: ServerSocket? = null

    /** 재생 엔진에 넘길 주소. 경로 구분자 '\'는 '/'로 바꿔 각 조각을 인코딩한다. */
    fun url(server: ServerConfig, path: String): Uri {
        // 휴대폰 안의 파일은 재생 엔진이 직접 연다.
        if (server.isLocal) return Uri.fromFile(java.io.File(path))
        val port = ensureStarted()
        val token = server.id.ifBlank { "s" } + "-" + server.share.hashCode().toUInt().toString(16)
        servers[token] = server
        val encoded = path.split('\\').filter { it.isNotEmpty() }.joinToString("/") { Uri.encode(it) }
        return Uri.parse("http://127.0.0.1:$port/$token/$encoded")
    }

    @Synchronized
    private fun ensureStarted(): Int {
        socket?.let { if (!it.isClosed) return it.localPort }
        val s = ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))
        socket = s
        Thread({
            while (!s.isClosed) {
                val client = try {
                    s.accept()
                } catch (e: SocketException) {
                    break
                } catch (e: Exception) {
                    // 다른 오류로 받는 스레드가 죽으면 열린 포트만 남아 재생이 계속 먹통이 된다.
                    // 소켓을 닫아 두면 다음 재생 때 새로 연다.
                    Log.w(TAG, "accept failed", e)
                    runCatching { s.close() }
                    break
                }
                pool.execute { handle(client) }
            }
        }, "local-stream-accept").apply { isDaemon = true }.start()
        return s.localPort
    }

    private fun handle(client: Socket) {
        client.use { sock ->
            try {
                sock.soTimeout = 30_000
                val input = BufferedInputStream(sock.getInputStream())
                val requestLine = readLine(input) ?: return
                val headers = mutableMapOf<String, String>()
                while (true) {
                    val line = readLine(input) ?: break
                    if (line.isEmpty()) break
                    val i = line.indexOf(':')
                    if (i > 0) headers[line.substring(0, i).trim().lowercase()] = line.substring(i + 1).trim()
                }
                val parts = requestLine.split(' ')
                if (parts.size < 2) return
                val method = parts[0]
                val segments = parts[1].substringBefore('?').trimStart('/').split('/')
                val server = servers[segments.firstOrNull()]
                val out = BufferedOutputStream(sock.getOutputStream(), CHUNK)
                if (server == null || segments.size < 2) {
                    out.write("HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".toByteArray())
                    out.flush()
                    return
                }
                val path = segments.drop(1).joinToString("\\") { Uri.decode(it) }

                var file = SmbRepository.openRead(server, path)
                try {
                    val size = file.fileInformation.standardInformation.endOfFile
                    // 파일 끝을 넘는 위치를 달라고 하면 "범위 밖"(416)으로 답한다.
                    // 전체 파일(200)로 답하면 재생 엔진이 처음부터 다시 받아 끝부분 탐색이 엉뚱하게 튄다.
                    val rangeHeader = headers["range"]
                    if (rangeHeader != null && size > 0 && (rangeStart(rangeHeader)?.let { it >= size } == true || isEmptySuffix(rangeHeader))) {
                        out.write("HTTP/1.1 416 Range Not Satisfiable\r\nContent-Range: bytes */$size\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".toByteArray())
                        out.flush()
                        return
                    }
                    val range = parseRange(rangeHeader, size)
                    val start = range?.first ?: 0L
                    val end = range?.second ?: (size - 1)
                    val length = (end - start + 1).coerceAtLeast(0)

                    val head = StringBuilder()
                    if (range != null) {
                        head.append("HTTP/1.1 206 Partial Content\r\n")
                        head.append("Content-Range: bytes $start-$end/$size\r\n")
                    } else {
                        head.append("HTTP/1.1 200 OK\r\n")
                    }
                    head.append("Content-Type: ${mimeOf(path)}\r\n")
                    head.append("Content-Length: $length\r\n")
                    head.append("Accept-Ranges: bytes\r\n")
                    head.append("Connection: close\r\n\r\n")
                    out.write(head.toString().toByteArray())
                    if (method == "HEAD") {
                        out.flush()
                        return
                    }

                    val buf = ByteArray(CHUNK)
                    var pos = start
                    var reopened = 0
                    while (pos <= end) {
                        val want = minOf(CHUNK.toLong(), end - pos + 1).toInt()
                        val n = try {
                            file.read(buf, pos, 0, want)
                        } catch (e: Exception) {
                            // 재생 중에 SMB 연결이 끊기면 영상이 멈추지 않도록, 새 연결로 파일을 다시 열어 그 자리부터 이어 읽는다.
                            if (++reopened > 2) throw e
                            Log.w(TAG, "read failed at $pos, reopening", e)
                            runCatching { file.close() }
                            file = SmbRepository.openRead(server, path)
                            continue
                        }
                        if (n <= 0) break
                        out.write(buf, 0, n)
                        pos += n
                        reopened = 0
                    }
                    out.flush()
                } finally {
                    runCatching { file.close() }
                }
            } catch (e: SocketException) {
                // 탐색할 때 재생 엔진이 이전 연결을 끊는 건 정상이다.
            } catch (e: Exception) {
                Log.w(TAG, "stream failed", e)
            }
        }
    }

    /** "bytes=시작-" 의 시작 위치. 끝에서부터 세는 형식이거나 읽을 수 없으면 null. */
    private fun rangeStart(header: String): Long? {
        if (!header.startsWith("bytes=")) return null
        return header.removePrefix("bytes=").substringBefore(',').substringBefore('-').trim().toLongOrNull()
    }

    /** "bytes=-0"처럼 끝에서 0바이트를 달라는, 줄 수 없는 요청. */
    private fun isEmptySuffix(header: String): Boolean {
        val spec = header.removePrefix("bytes=").substringBefore(',').trim()
        return spec.startsWith("-") && spec.removePrefix("-").trim().toLongOrNull() == 0L
    }

    private fun parseRange(header: String?, size: Long): Pair<Long, Long>? {
        if (header == null || !header.startsWith("bytes=") || size <= 0) return null
        val spec = header.removePrefix("bytes=").substringBefore(',').trim()
        val dash = spec.indexOf('-')
        if (dash < 0) return null
        val a = spec.substring(0, dash).trim()
        val b = spec.substring(dash + 1).trim()
        return if (a.isEmpty()) {
            val suffix = b.toLongOrNull() ?: return null
            (size - suffix).coerceAtLeast(0) to size - 1
        } else {
            val s = a.toLongOrNull() ?: return null
            val e = b.toLongOrNull()?.coerceAtMost(size - 1) ?: (size - 1)
            if (s > e) null else s to e
        }
    }

    private fun readLine(input: InputStream): String? {
        val sb = StringBuilder()
        while (true) {
            val c = input.read()
            if (c == -1) return if (sb.isEmpty()) null else sb.toString()
            if (c == '\n'.code) return sb.toString().trimEnd('\r')
            sb.append(c.toChar())
            if (sb.length > 8192) return sb.toString()
        }
    }

    private fun mimeOf(path: String): String = when (path.substringAfterLast('.', "").lowercase()) {
        "mp4", "m4v" -> "video/mp4"
        "mkv" -> "video/x-matroska"
        "webm" -> "video/webm"
        "avi" -> "video/x-msvideo"
        "mov" -> "video/quicktime"
        "ts", "m2ts", "mts" -> "video/mp2t"
        "srt" -> "application/x-subrip"
        "smi" -> "application/smil"
        else -> "application/octet-stream"
    }
}
