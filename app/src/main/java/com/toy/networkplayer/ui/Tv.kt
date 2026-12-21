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
