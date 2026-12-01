package com.example.interfaceui.service

import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.room.withTransaction
import com.example.interfaceui.data.AppDatabase
import com.example.interfaceui.data.FireAlertReceipt
import com.example.interfaceui.data.NotificationEntity
import com.example.interfaceui.ui1.EmergencyAlertActivity
import com.example.interfaceui.util.AlertNotificationVisuals
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONObject
import java.util.UUID

internal object FireAlerts {
    const val TOPIC = "alerts/fire_confirmed"
    const val TYPE = "fire_confirmed"
    private const val CHANNEL_ID = "auditoryassist_fire_alerts"
    private const val MAX_AGE_MS = 60_000L
    private const val RECEIPT_RETENTION_MS = 300_000L
    private const val NOTIFICATION_ID = 1
    private const val TAG = "FireAlerts"

    private val deliveryLock = Mutex()

    suspend fun fromMqtt(context: Context, payload: String) {
        val json = runCatching { JSONObject(payload) }.getOrNull() ?: return
        if (json.optString("type") != TYPE) return
        val timestamp = json.optLong("ts_ms", json.optLong("timestamp_ms"))
        val eventId = json.optString("event_id").ifBlank {
            "legacy-mqtt-${UUID.nameUUIDFromBytes(payload.toByteArray(Charsets.UTF_8))}"
        }
        receive(context, eventId, timestamp, json.optString("title"), json.optString("body"))
    }

    suspend fun fromFcm(context: Context, data: Map<String, String>) {
        if (data["type"] != TYPE) return
        val eventId = data["event_id"] ?: return
        val timestamp = data["ts_ms"]?.toLongOrNull() ?: return
        receive(context, eventId, timestamp, data["title"].orEmpty(), data["body"].orEmpty())
    }

    private suspend fun receive(
        context: Context,
        eventId: String,
        timestamp: Long,
        title: String,
        body: String
    ) {
        if (eventId.isBlank() || eventId.length > 128) return
        val alertTitle = title.ifBlank { "화재 감지" }
        val alertBody = body.ifBlank { "화재 위험이 감지되었습니다. 즉시 대피하세요." }

        try {
            deliveryLock.withLock {
                val now = System.currentTimeMillis()
                if (timestamp <= 0 || timestamp !in (now - MAX_AGE_MS)..(now + MAX_AGE_MS)) {
                    return@withLock
                }

                val database = AppDatabase.getDatabase(context)
                val dao = database.notificationDao()
                val posted = database.withTransaction {
                    dao.deleteOldFireReceipts(now - RECEIPT_RETENTION_MS)
                    val inserted = dao.insertFireReceipt(FireAlertReceipt(eventId, now)) != -1L
                    if (inserted) {
                        dao.insert(NotificationEntity(
                            title = alertTitle,
                            message = alertBody,
                            createdAt = timestamp
                        ))
                        false
                    } else {
                        dao.wasFireAlertPosted(eventId)
                    }
                }
                if (!posted && show(context, eventId, alertTitle, alertBody)) {
                    dao.markFireAlertPosted(eventId)
                    Log.i(TAG, "화재 확정 알림 게시: $eventId")
                }
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.e(TAG, "화재 알림 처리 실패: $eventId", e)
        }
    }

    @SuppressLint("MissingPermission")
    private fun show(context: Context, eventId: String, title: String, body: String): Boolean {
        if (!NotificationManagerCompat.from(context).areNotificationsEnabled()) return false
        val manager = context.getSystemService(NotificationManager::class.java) ?: return false

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            manager.createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "화재 긴급 알림", NotificationManager.IMPORTANCE_HIGH)
                    .apply { enableVibration(true) }
            )
            if (manager.getNotificationChannel(CHANNEL_ID)?.importance == NotificationManager.IMPORTANCE_NONE) {
                return false
            }
        }

        if (Build.VERSION.SDK_INT >= 34 && !manager.canUseFullScreenIntent()) {
            Log.w(TAG, "전체 화면 알림 권한이 꺼져 있습니다.")
        }

        val intent = Intent(context, EmergencyAlertActivity::class.java).apply {
            data = Uri.Builder().scheme("auditoryassist").authority("fire")
                .appendPath(eventId).build()
            putExtra("title", title)
            putExtra("body", body)
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val openAlert = PendingIntent.getActivity(
            context, 0, intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val builder = NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(AlertNotificationVisuals.smallIconRes())
            .setLargeIcon(AlertNotificationVisuals.largeIconBitmap(context, TYPE))
            .setContentTitle("긴급: $title")
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setContentIntent(openAlert)
            .setFullScreenIntent(openAlert, true)
            .setOnlyAlertOnce(true)
            .setAutoCancel(true)

        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            builder.setDefaults(NotificationCompat.DEFAULT_VIBRATE)
        }
        manager.notify(eventId, NOTIFICATION_ID, builder.build())
        return true
    }
}
