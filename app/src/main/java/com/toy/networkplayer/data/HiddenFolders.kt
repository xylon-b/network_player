package com.toy.networkplayer.data

import android.content.Context
import android.content.SharedPreferences
import androidx.compose.runtime.mutableStateListOf
import org.json.JSONArray
import org.json.JSONObject
import java.security.MessageDigest
import java.security.SecureRandom

/** 숨긴 폴더 하나. share가 비어 있지 않고 path가 비어 있으면 공유 폴더 전체를 숨긴 것. */
data class HiddenFolder(val serverId: String, val serverName: String, val share: String, val path: String, val name: String)

/**
 * 이 기기에서만 숨길 폴더 목록과 숨김을 풀 때 쓰는 PIN.
 * 기기 안의 설정(SharedPreferences)에만 저장하니 폰과 TV가 서로 따로 정해진다.
 * 숨긴 폴더와 그 안의 모든 것은 목록, 펼쳐 보기, 검색, 랜덤 재생, 즐겨찾기에서 빠진다(실제 폴더는 그대로).
 */
object HiddenFolders {
    private const val KEY_LIST = "list"
    private const val KEY_PIN = "pin_hash"
    private const val KEY_SALT = "pin_salt"

    private var prefs: SharedPreferences? = null
    private val items = mutableStateListOf<HiddenFolder>()

    fun init(context: Context) {
        if (prefs != null) return
        val p = context.getSharedPreferences("hidden_folders", Context.MODE_PRIVATE)
        prefs = p
        runCatching {
            val arr = JSONArray(p.getString(KEY_LIST, "[]"))
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                items += HiddenFolder(o.getString("id"), o.optString("sname"), o.optString("share"), o.optString("path"), o.optString("name"))
            }
        }
    }

    fun all(): List<HiddenFolder> = items.toList()

    /** 공유 이름 없이 저장한 서버의 공유 목록에 나오는 항목인지(이름 = 공유 이름, 경로 없음). */
    private fun isShareEntry(server: ServerConfig, entry: SmbEntry) = server.share.isBlank() && entry.path.isEmpty()

    private fun shareOf(server: ServerConfig, entry: SmbEntry) = if (isShareEntry(server, entry)) entry.name else server.share

    /** 이 항목이 숨긴 폴더이거나 숨긴 폴더 안에 있는지. */
    fun isHidden(server: ServerConfig, entry: SmbEntry): Boolean {
        if (items.isEmpty()) return false
        val share = shareOf(server, entry)
        val path = if (isShareEntry(server, entry)) "" else entry.path
        val sep = server.separator
        return items.any { h ->
            h.serverId == server.id && h.share.equals(share, ignoreCase = true) && (
                h.path.isEmpty() ||
                    path.equals(h.path, ignoreCase = true) ||
                    path.lowercase().startsWith(h.path.lowercase() + sep)
                )
        }
    }

    /** 숨긴 것을 뺀 목록. */
    fun visible(server: ServerConfig, entries: List<SmbEntry>): List<SmbEntry> =
        if (items.isEmpty()) entries else entries.filter { !isHidden(server, it) }

    fun hide(server: ServerConfig, entry: SmbEntry) {
        if (isHidden(server, entry)) return
        val share = shareOf(server, entry)
        val path = if (isShareEntry(server, entry)) "" else entry.path
        items += HiddenFolder(server.id, server.name.ifBlank { server.host }, share, path, entry.name)
        save()
    }

    fun unhide(h: HiddenFolder) {
        items.remove(h)
        save()
    }

    /** 숨긴 폴더가 어디에 있는지 사람이 읽기 좋게. */
    fun describe(h: HiddenFolder): String = when {
        h.serverId == ServerConfig.LOCAL_ID -> h.path
        h.path.isEmpty() -> "${h.serverName} · ${h.share} (공유 폴더 전체)"
        else -> "${h.serverName} · ${h.share}\\${h.path}"
    }

    // ---- PIN ----

    fun hasPin(): Boolean = prefs?.getString(KEY_PIN, null) != null

    fun setPin(pin: String) {
        val salt = ByteArray(16).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }
        prefs?.edit()?.putString(KEY_SALT, salt)?.putString(KEY_PIN, hash(salt, pin))?.apply()
    }

    fun checkPin(pin: String): Boolean {
        val p = prefs ?: return false
        val salt = p.getString(KEY_SALT, null) ?: return false
        return p.getString(KEY_PIN, null) == hash(salt, pin)
    }

    private fun hash(salt: String, pin: String) =
        MessageDigest.getInstance("SHA-256").digest((salt + pin).toByteArray()).joinToString("") { "%02x".format(it) }

    private fun save() {
        val arr = JSONArray()
        items.forEach {
            arr.put(JSONObject().put("id", it.serverId).put("sname", it.serverName).put("share", it.share).put("path", it.path).put("name", it.name))
        }
        prefs?.edit()?.putString(KEY_LIST, arr.toString())?.apply()
    }
}
