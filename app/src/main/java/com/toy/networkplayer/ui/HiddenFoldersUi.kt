package com.toy.networkplayer.ui

import android.widget.Toast
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.toy.networkplayer.data.HiddenFolders
import com.toy.networkplayer.data.ServerConfig
import com.toy.networkplayer.data.SmbEntry

private const val PIN_MIN = 4
private const val PIN_MAX = 8

/** PIN 입력 창. confirm이면 두 번 입력받아 같은지 확인한다(새 PIN 만들 때). */
@Composable
fun PinDialog(title: String, message: String, confirm: Boolean, onDismiss: () -> Unit, onDone: (String) -> Unit) {
    var first by remember { mutableStateOf<String?>(null) }
    var pin by remember { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    val focus = remember { FocusRequester() }
    LaunchedEffect(first) { runCatching { focus.requestFocus() } }
    val valid = pin.length in PIN_MIN..PIN_MAX

    fun submit() {
        if (!valid) return
        if (confirm && first == null) {
            first = pin
            pin = ""
            error = null
        } else if (confirm && first != pin) {
            first = null
            pin = ""
            error = "두 번 입력한 PIN이 달라요. 처음부터 다시 입력해 주세요"
        } else {
            onDone(pin)
        }
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = {
            Column {
                Text(
                    if (confirm && first != null) "확인을 위해 한 번 더 입력해 주세요" else message,
                    style = MaterialTheme.typography.bodyMedium,
                )
                OutlinedTextField(
                    value = pin,
                    onValueChange = { v -> if (v.length <= PIN_MAX && v.all { it.isDigit() }) pin = v },
                    singleLine = true,
                    isError = error != null,
                    supportingText = { Text(error ?: "숫자 $PIN_MIN~${PIN_MAX}자리") },
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword),
                    keyboardActions = androidx.compose.foundation.text.KeyboardActions(onDone = { submit() }),
                    modifier = Modifier.fillMaxWidth().padding(top = 12.dp).focusRequester(focus),
                )
            }
        },
        confirmButton = { TextButton(enabled = valid, onClick = { submit() }) { Text(if (confirm && first == null) "다음" else "확인") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("취소") } },
    )
}

/**
 * 폴더 숨기기. PIN이 아직 없으면 먼저 만들게 한 뒤 숨긴다.
 * target이 null이 아니면 진행하고, 끝나면 onFinished(숨겼는지)를 부른다.
 */
@Composable
fun HideFolderFlow(server: ServerConfig, target: SmbEntry?, onFinished: (hidden: Boolean) -> Unit) {
    val context = LocalContext.current
    val e = target ?: return
    fun hideNow() {
        HiddenFolders.hide(server, e)
        Toast.makeText(context, "'${e.name}' 폴더를 이 기기에서 숨겼어요", Toast.LENGTH_SHORT).show()
        onFinished(true)
    }
    if (HiddenFolders.hasPin()) {
        LaunchedEffect(e) { hideNow() }
    } else {
        PinDialog(
            title = "숨김용 PIN 만들기",
            message = "숨긴 폴더를 다시 보이게 하려면 이 PIN이 필요해요. 처음 한 번만 만들면 돼요.",
            confirm = true,
            onDismiss = { onFinished(false) },
            onDone = { pin ->
                HiddenFolders.setPin(pin)
                hideNow()
            },
        )
    }
}

/** 설정 > 숨긴 폴더. PIN을 맞혀야 목록이 보인다. */
@Composable
fun HiddenFoldersDialog(onDismiss: () -> Unit) {
    val context = LocalContext.current
    var unlocked by remember { mutableStateOf(!HiddenFolders.hasPin()) }
    var changingPin by remember { mutableStateOf(false) }
    var wrong by remember { mutableStateOf(0) }

    if (!unlocked) {
        PinDialog(
            title = "PIN 입력",
            message = if (wrong > 0) "PIN이 맞지 않아요 ($wrong 번 틀림)" else "숨긴 폴더를 보려면 PIN을 입력해 주세요",
            confirm = false,
            onDismiss = onDismiss,
            onDone = { pin -> if (HiddenFolders.checkPin(pin)) unlocked = true else wrong++ },
        )
        return
    }
    if (changingPin) {
        PinDialog(
            title = "새 PIN",
            message = "새로 쓸 PIN을 입력해 주세요",
            confirm = true,
            onDismiss = { changingPin = false },
            onDone = { pin ->
                HiddenFolders.setPin(pin)
                changingPin = false
                Toast.makeText(context, "PIN을 바꿨어요", Toast.LENGTH_SHORT).show()
            },
        )
        return
    }
    val list = HiddenFolders.all()
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("이 기기에서 숨긴 폴더 ${list.size}개") },
        text = {
            Column(Modifier.heightIn(max = 420.dp).verticalScroll(rememberScrollState())) {
                Text(
                    "숨긴 폴더와 그 안의 모든 것은 목록, 펼쳐 보기, 검색, 랜덤 재생, 즐겨찾기에서 빠져요. 다른 기기에는 영향이 없어요. " +
                        "폴더를 숨기려면 폴더를 꾹 눌러(리모컨은 확인 버튼을 길게) '이 기기에서 숨기기'를 고르세요.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                if (list.isEmpty()) Text("아직 없어요", Modifier.padding(top = 16.dp))
                list.forEach { h ->
                    HorizontalDivider(Modifier.padding(vertical = 6.dp))
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(h.name.ifBlank { h.share }, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text(HiddenFolders.describe(h), maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        TextButton(modifier = Modifier.tvFocus(), onClick = {
                            HiddenFolders.unhide(h)
                            Toast.makeText(context, "다시 보이게 했어요. 목록을 새로고침하면 나타나요", Toast.LENGTH_SHORT).show()
                        }) { Text("다시 보이기") }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("닫기") } },
        dismissButton = { if (HiddenFolders.hasPin()) TextButton(onClick = { changingPin = true }) { Text("PIN 바꾸기") } },
    )
}
