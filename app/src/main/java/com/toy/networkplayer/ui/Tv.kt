package com.toy.networkplayer.ui

import android.app.UiModeManager
import android.content.Context
import android.content.pm.PackageManager
import android.content.res.Configuration
import androidx.compose.foundation.border
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.draw.scale
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp

/** TV(구글 TV, 안드로이드 TV)에서 돌고 있는지. */
object Device {
    private var cached: Boolean? = null

    fun isTv(context: Context): Boolean = cached ?: run {
        val ui = context.getSystemService(Context.UI_MODE_SERVICE) as? UiModeManager
        val tv = ui?.currentModeType == Configuration.UI_MODE_TYPE_TELEVISION ||
            context.packageManager.hasSystemFeature(PackageManager.FEATURE_LEANBACK)
        cached = tv
        tv
    }
}

@Composable
fun isTv(): Boolean {
    val context = LocalContext.current
    return remember { Device.isTv(context) }
}

/**
 * 리모컨 방향키로 고른 칸이 잘 보이도록 테두리를 두르고 살짝 키운다.
 * 클릭/포커스 받는 Modifier 앞(바깥)에 붙인다. 터치로 쓸 때는 포커스가 생기지 않아 아무 일도 없다.
 */
fun Modifier.tvFocus(): Modifier = composed {
    var focused by remember { mutableStateOf(false) }
    this
        .onFocusChanged { focused = it.hasFocus }
        .then(if (focused) Modifier.scale(1.04f).border(3.dp, Color(0xFF4FC3F7), RoundedCornerShape(10.dp)) else Modifier)
}

/**
 * TV 리모컨에서 가운데(확인) 버튼을 꾹 누르면 [onLongClick], 짧게 누르면 [onClick].
 * Compose의 combinedClickable은 리모컨 길게 누르기를 잡지 못해서 키를 직접 본다.
 * 메뉴 버튼도 길게 누르기로 친다. 폰에서는 아무 일도 하지 않는다. tvFocus 바깥(앞)에 붙인다.
 */
fun Modifier.tvPress(onClick: () -> Unit, onLongClick: () -> Unit): Modifier = composed {
    if (!isTv()) return@composed this
    var downAt by remember { mutableStateOf(0L) }
    var fired by remember { mutableStateOf(false) }
    this.onPreviewKeyEvent { e ->
        val ok = e.key == Key.DirectionCenter || e.key == Key.Enter || e.key == Key.NumPadEnter
        when {
            e.key == Key.Menu && e.type == KeyEventType.KeyUp -> { onLongClick(); true }
            e.key == Key.Menu -> true
            !ok -> false
            e.type == KeyEventType.KeyDown -> {
                if (e.nativeKeyEvent.repeatCount == 0) {
                    downAt = System.currentTimeMillis()
                    fired = false
                } else if (!fired && System.currentTimeMillis() - downAt >= LONG_PRESS_MS) {
                    fired = true
                    onLongClick()
                }
                true
            }
            e.type == KeyEventType.KeyUp -> {
                if (!fired) {
                    // 반복 키가 안 오는 리모컨도 있어서, 뗄 때 누른 시간으로 한 번 더 본다.
                    if (downAt > 0 && System.currentTimeMillis() - downAt >= LONG_PRESS_MS) onLongClick() else onClick()
                }
                fired = false
                downAt = 0L
                true
            }
            else -> false
        }
    }
}

private const val LONG_PRESS_MS = 500L
