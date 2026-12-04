package com.example.interfaceui.util

import android.content.Context
import android.graphics.Bitmap
import androidx.appcompat.content.res.AppCompatResources
import androidx.core.graphics.drawable.toBitmap
import com.example.interfaceui.R

object AlertNotificationVisuals {
    private val coWord = Regex("""(?<![a-z0-9])(?:co(?!₂)|mq[-_ ]?7)(?![a-z0-9])""")
    private val gasWord = Regex("""(?<![a-z0-9])(?:gas|mq[-_ ]?5)(?![a-z0-9])""")

    fun resolveType(explicitType: String?, title: String?, body: String?): String {
        return normalizeExplicitType(explicitType)
            ?: inferType(title)
            ?: inferType(body)
            ?: "system"
    }

    private fun inferType(value: String?): String? {
        val text = value.orEmpty().trim().lowercase()
        return when {
            text.contains("화재 확정") || text.contains("fire_confirmed") || text.contains("all_true") -> "fire_confirmed"
            text.contains("ai 불") || text.contains("ai_fire") || text.contains("ai_d_fire") ||
                (text.contains("ai") && text.contains("카메라") &&
                    (text.contains("화재") || text.contains("불이") || text.contains("불꽃"))) -> "ai_fire"
            text.contains("fire_alert") -> "fire_alert"
            text.contains("불꽃") || text.contains("flame") -> "flame"
            text.contains("일산화탄소") || coWord.containsMatchIn(text) -> "co"
            text.contains("가스") || gasWord.containsMatchIn(text) -> "gas"
            text.contains("수위") || text.contains("누수") || text.contains("물 넘침") || text.contains("water") -> "water"
            text.contains("초인종") || text.contains("button_pressed") || text.contains("doorbell") -> "doorbell"
            text.contains("화재") -> "fire_alert"
            else -> null
        }
    }

    private fun normalizeExplicitType(type: String?): String? {
        val t = type?.trim()?.lowercase() ?: return null
        return when (t) {
            "fire_confirmed", "all_true" -> "fire_confirmed"
            "fire_alert", "fire" -> "fire_alert"
            "ai_fire", "ai_d_fire" -> "ai_fire"
            "flame", "shz", "shz_detected" -> "flame"
            "gas", "mq5" -> "gas"
            "co", "mq7" -> "co"
            "water", "water_level" -> "water"
            "doorbell", "button_pressed" -> "doorbell"
            else -> null
        }
    }

    fun largeIconBitmap(context: Context, type: String): Bitmap? {
        val resId = largeIconRes(type)
        val drawable = AppCompatResources.getDrawable(context, resId) ?: return null
        return drawable.toBitmap(128, 128)
    }

    fun largeIconRes(type: String): Int {
        return when (type) {
            "fire_confirmed", "fire_alert" -> R.drawable.ic_fire_alert
            "ai_fire" -> R.drawable.ic_alert_ai_fire
            "flame" -> R.drawable.ic_alert_flame
            "gas" -> R.drawable.ic_alert_gas
            "co" -> R.drawable.ic_alert_co
            "water" -> R.drawable.ic_alert_water
            "doorbell" -> R.drawable.ic_alert_doorbell
            else -> R.drawable.ic_notification
        }
    }

    // 상태 표시줄에서는 Android의 작은 알림 아이콘 규격에 맞춰 공통 종 모양을 사용한다.
    fun smallIconRes(): Int = R.drawable.ic_notification
}
