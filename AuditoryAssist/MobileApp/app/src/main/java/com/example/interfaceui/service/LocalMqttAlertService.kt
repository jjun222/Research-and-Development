package com.example.interfaceui.service

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.IBinder
import androidx.core.app.ActivityCompat
import androidx.core.app.NotificationCompat
import com.example.interfaceui.MainActivity
import com.example.interfaceui.MqttHelper
import com.example.interfaceui.R
import com.example.interfaceui.broker.BrokerBootstrap
import com.example.interfaceui.data.AppDatabase
import com.example.interfaceui.data.NotificationEntity
import com.example.interfaceui.net.CameraRegistryStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONObject
import com.example.interfaceui.util.AlertNotificationVisuals

class LocalMqttAlertService : Service() {
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    @Volatile
    private var destroyed = false

    private var lastFailureNotificationAt = 0L

    private val mqttListener: (String, String) -> Unit = listener@{ topic, payload ->
        // AI 카메라가 registry/status로 video_url을 보내면 백그라운드에서도 저장한다.
        if (CameraRegistryStore.handleMqttMessage(applicationContext, topic, payload)) {
            return@listener
        }

        if (isAlertTopic(topic)) {
            handleAlertMessage(topic, payload)
        }
    }

    override fun onCreate() {
        super.onCreate()
        destroyed = false
        createChannels()
        startForeground(FOREGROUND_ID, buildServiceNotification())
        startMqtt()
    }

    override fun onDestroy() {
        destroyed = true
        MqttHelper.instance?.removeMessageListener(mqttListener)
        serviceScope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun startMqtt() {
        attemptMqttConnect()
    }

    private fun attemptMqttConnect() {
        if (destroyed) return

        BrokerBootstrap.prepare(applicationContext) { result ->
            if (destroyed) return@prepare

            if (!result.connected) {
                maybeShowConnectionFailure(result.errorMessage)
                scheduleReconnect()
                return@prepare
            }

            val helper = MqttHelper.instance ?: run {
                scheduleReconnect()
                return@prepare
            }

            helper.removeMessageListener(mqttListener)
            helper.addMessageListener(mqttListener)

            // 판단 서버에서 앱 알림용으로 보내는 권장 토픽
            helper.subscribe("alerts/#", qos = 1)

            // 기존 센서 raw topic 호환용
            helper.subscribe("shz/sensor", qos = 1)
            helper.subscribe("mq7/sensor", qos = 1)
            helper.subscribe("gas/sensor", qos = 1)
            helper.subscribe("AI_fire_alert", qos = 1)
            helper.subscribe("water_level/sensor", qos = 1)
            helper.subscribe("doorbell/sensor", qos = 1)

            // 혹시 기존/별칭 토픽이 들어오는 경우를 대비
            helper.subscribe("mq5/sensor", qos = 1)
            helper.subscribe("co/sensor", qos = 1)
            helper.subscribe("flame/sensor", qos = 1)
            helper.subscribe("AI_D_fire", qos = 1)

            // AI 카메라 video_url 자동 저장용
            helper.subscribe("interfaceui/registry/hello/#", qos = 1)
            helper.subscribe("interfaceui/status/publisher/AI_D_fire", qos = 1)

            // registry 재전송 요청. 판단 서버/장치가 지원하지 않아도 영향 없음.
            requestRegistryHello(helper)

            PushTokenRegistrar.flushPendingToken(applicationContext)
        }
    }

    private fun scheduleReconnect() {
        if (destroyed) return

        serviceScope.launch {
            delay(RECONNECT_DELAY_MS)
            if (!destroyed) {
                attemptMqttConnect()
            }
        }
    }

    private fun maybeShowConnectionFailure(errorMessage: String?) {
        val now = System.currentTimeMillis()
        if (now - lastFailureNotificationAt < FAILURE_NOTIFICATION_THROTTLE_MS) return

        lastFailureNotificationAt = now

        showSystemNotification(
            title = "MQTT 연결 실패",
            body = errorMessage ?: "로컬 알림 서비스가 MQTT Broker 연결을 재시도 중입니다.",
            type = "system"
        )
    }

    private fun requestRegistryHello(helper: MqttHelper) {
        val payload = JSONObject()
            .put("request", "hello")
            .put("source", "android_local_service")
            .put("ts_ms", System.currentTimeMillis())
            .toString()

        helper.publish(
            topic = "interfaceui/registry/request",
            payload = payload,
            qos = 1,
            retain = false
        )
    }

    private fun isAlertTopic(topic: String): Boolean {
        return topic.startsWith("alerts/") ||
                topic == "shz/sensor" ||
                topic == "mq7/sensor" ||
                topic == "gas/sensor" ||
                topic == "AI_fire_alert" ||
                topic == "water_level/sensor" ||
                topic == "doorbell/sensor" ||
                topic == "mq5/sensor" ||
                topic == "co/sensor" ||
                topic == "flame/sensor" ||
                topic == "AI_D_fire"
    }

    private fun handleAlertMessage(topic: String, payload: String) {
        if (topic == FireAlerts.TOPIC) {
            serviceScope.launch {
                FireAlerts.fromMqtt(applicationContext, payload)
            }
            return
        }

        val parsed = parseAlertOrNull(topic, payload) ?: return
        if (parsed.type == "fire_confirmed") return

        serviceScope.launch {
            AppDatabase.getDatabase(applicationContext)
                .notificationDao()
                .insert(
                    NotificationEntity(
                        title = parsed.title,
                        message = parsed.body,
                        createdAt = parsed.timestampMs
                    )
                )
        }

        showSystemNotification(parsed.title, parsed.body, parsed.type)
    }

    private fun parseAlertOrNull(topic: String, payload: String): ParsedAlert? {
        val fallbackType = typeFromTopic(topic)

        return try {
            val json = JSONObject(payload)

            if (isNormalPayload(json)) {
                return null
            }

            val type = json.optString("type").ifBlank { fallbackType }
            val isServerAlertTopic = topic.startsWith("alerts/")

            if (!isServerAlertTopic && !isDetectedPayload(topic, json)) {
                return null
            }

            val title = json.optString("title").ifBlank { titleForType(type) }
            val body = json.optString("body").ifBlank {
                json.optString("message").ifBlank { bodyForType(type) }
            }

            val timestampMs = payloadTimestampMsOrNull(json) ?: System.currentTimeMillis()

            ParsedAlert(
                type = type,
                level = json.optString("level", defaultLevelForType(type)),
                title = title,
                body = body,
                timestampMs = timestampMs
            )
        } catch (_: Exception) {
            parseTextAlertOrNull(topic, payload)
        }
    }

    private fun typeFromTopic(topic: String): String {
        return when (topic) {
            "shz/sensor", "flame/sensor" -> "flame"
            "mq7/sensor", "co/sensor" -> "co"
            "gas/sensor", "mq5/sensor" -> "gas"
            "AI_fire_alert", "AI_D_fire" -> "ai_fire"
            "water_level/sensor" -> "water"
            "doorbell/sensor" -> "doorbell"
            else -> when {
                topic == "alerts/fire_confirmed" -> "fire_confirmed"
                topic == "alerts/all_true" -> "fire_confirmed"
                topic.startsWith("alerts/fire_confirmed") -> "fire_confirmed"
                topic.startsWith("alerts/all_true") -> "fire_confirmed"
                topic.startsWith("alerts/fire") -> "fire_alert"
                topic.startsWith("alerts/gas") -> "gas"
                topic.startsWith("alerts/co") -> "co"
                topic.startsWith("alerts/water") -> "water"
                topic.startsWith("alerts/doorbell") -> "doorbell"
                else -> "system"
            }
        }
    }

    private fun isNormalPayload(json: JSONObject): Boolean {
        val values = listOf(
            json.optString("status", ""),
            json.optString("event", ""),
            json.optString("state", ""),
            json.optString("type", ""),
            json.optString("message", ""),
            json.optString("body", "")
        ).map { it.trim().lowercase() }

        return values.any { isNormalValue(it) }
    }

    private fun isNormalValue(value: String): Boolean {
        if (value.isBlank()) return false

        /*
         * 중요:
         * contains("normal") 방식 사용 금지.
         * "ABNORMAL" 안에 "normal"이 포함되어 있어 수위/초인종 위험 이벤트를 정상으로 오판할 수 있음.
         */
        if (value.contains("abnormal") || value.contains("비정상")) {
            return false
        }

        val normalExactWords = setOf(
            "0",
            "false",
            "off",
            "normal",
            "clear",
            "safe",
            "ok",
            "정상"
        )

        if (value in normalExactWords) return true

        // 한국어 정상 보고는 "정상 보고", "상태 정상"처럼 들어올 수 있어 별도 처리
        if (value.contains("정상") && !value.contains("비정상")) return true

        return value == "status_normal" ||
                value == "normal_report" ||
                value == "normal_state"
    }

    private fun isDetectedPayload(topic: String, json: JSONObject): Boolean {
        val status = json.optString("status", "").trim().lowercase()
        val event = json.optString("event", "").trim().lowercase()
        val state = json.optString("state", "").trim().lowercase()
        val message = json.optString("message", "").trim().lowercase()
        val body = json.optString("body", "").trim().lowercase()
        val jsonType = json.optString("type", "").trim().lowercase()
        val type = typeFromTopic(topic)

        val joined = listOf(status, event, state, message, body, jsonType).joinToString(" ")

        /*
         * 수위/초인종은 ABNORMAL, water_detected, button_pressed,
         * 수위 감지, 초인종 감지, 버튼 감지 등 여러 형태로 들어올 수 있어서 넓게 처리한다.
         */
        val dangerWords = listOf(
            "abnormal",
            "비정상",
            "위험",
            "감지",
            "화재",
            "detected",
            "detect",
            "alert",
            "warning",
            "danger",
            "fire",
            "gas",
            "co",
            "flame",
            "smoke",
            "pressed",
            "press",
            "button",
            "doorbell",
            "ring",
            "bell",
            "water",
            "level",
            "leak",
            "flood",
            "overflow",
            "wet",
            "high",
            "수위",
            "물",
            "누수",
            "초인종",
            "버튼"
        )

        if (dangerWords.any { word -> joined.contains(word) }) {
            return true
        }

        if (json.optBoolean("detected", false)) return true
        if (json.optBoolean("alert", false)) return true
        if (json.optBoolean("pressed", false)) return true
        if (json.optBoolean("button", false)) return true
        if (json.optBoolean("ring", false)) return true
        if (json.optBoolean("bell", false)) return true
        if (json.optBoolean("wet", false)) return true
        if (json.optBoolean("overflow", false)) return true
        if (json.optBoolean("water", false)) return true

        val intFields = listOf(
            "detected",
            "alert",
            "pressed",
            "button",
            "ring",
            "bell",
            "wet",
            "overflow",
            "water"
        )

        if (intFields.any { field -> json.optInt(field, 0) == 1 }) {
            return true
        }

        if (type == "flame" && event.contains("shz_detected")) return true
        if (type == "ai_fire" && event.contains("fire_detected")) return true
        if (type == "water" && event.contains("water")) return true
        if (type == "water" && event.contains("level")) return true
        if (type == "water" && event.contains("overflow")) return true
        if (type == "doorbell" && event.contains("doorbell")) return true
        if (type == "doorbell" && event.contains("button")) return true
        if (type == "doorbell" && event.contains("pressed")) return true

        return false
    }

    private fun parseTextAlertOrNull(topic: String, payload: String): ParsedAlert? {
        if (isNormalText(payload)) {
            return null
        }

        if (!isDetectedText(payload)) {
            return null
        }

        val type = typeFromTopic(topic)

        return ParsedAlert(
            type = type,
            level = defaultLevelForType(type),
            title = titleForType(type),
            body = bodyForType(type),
            timestampMs = System.currentTimeMillis()
        )
    }

    private fun isDetectedText(payload: String): Boolean {
        val lower = payload.trim().lowercase()

        val dangerExactWords = setOf(
            "1",
            "true",
            "on",
            "abnormal",
            "detected",
            "alert",
            "warning",
            "danger",
            "pressed",
            "wet",
            "overflow",
            "감지",
            "위험",
            "비정상"
        )

        if (lower in dangerExactWords) return true

        val dangerContainsWords = listOf(
            "abnormal",
            "detected",
            "detect",
            "alert",
            "warning",
            "danger",
            "fire",
            "flame",
            "gas",
            "co",
            "smoke",
            "ring",
            "pressed",
            "press",
            "button",
            "doorbell",
            "bell",
            "water",
            "level",
            "leak",
            "flood",
            "overflow",
            "wet",
            "감지",
            "위험",
            "화재",
            "수위",
            "물",
            "누수",
            "초인종",
            "버튼"
        )

        return dangerContainsWords.any { word -> lower.contains(word) }
    }

    private fun isNormalText(payload: String): Boolean {
        val lower = payload.trim().lowercase()
        return isNormalValue(lower)
    }

    private fun payloadTimestampMsOrNull(json: JSONObject): Long? {
        return when {
            json.has("timestamp_ms") -> json.optLong("timestamp_ms", 0L).takeIf { it > 0L }
            json.has("ts_ms") -> json.optLong("ts_ms", 0L).takeIf { it > 0L }
            else -> null
        }
    }

    private fun titleForType(type: String): String {
        return when (type) {
            "fire_alert" -> "화재 관련 알림"
            "ai_fire" -> "AI 불 감지"
            "flame" -> "불꽃 감지"
            "gas" -> "가스 감지"
            "co" -> "일산화탄소 감지"
            "water" -> "수위 감지"
            "doorbell" -> "초인종 감지"
            else -> "시스템 알림"
        }
    }

    private fun bodyForType(type: String): String {
        return when (type) {
            "fire_alert" -> "화재 관련 신호가 수신되었습니다."
            "ai_fire" -> "AI 카메라에서 불이 감지되었습니다."
            "flame" -> "불꽃 센서가 감지되었습니다."
            "gas" -> "가스 센서가 위험 상태를 감지했습니다."
            "co" -> "일산화탄소 센서가 위험 상태를 감지했습니다."
            "water" -> "수위 센서가 감지되었습니다. 물 넘침 또는 누수 상태를 확인해주세요."
            "doorbell" -> "초인종 버튼이 감지되었습니다. 출입문을 확인해주세요."
            else -> "시스템 알림이 수신되었습니다."
        }
    }

    private fun defaultLevelForType(type: String): String {
        return when (type) {
            "fire_confirmed" -> "critical"
            "fire_alert" -> "warning"
            "ai_fire" -> "warning"
            "flame", "gas", "co" -> "warning"
            "water", "doorbell" -> "info"
            else -> "info"
        }
    }

    private fun createChannels() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return

        val manager = getSystemService(NotificationManager::class.java)

        manager.createNotificationChannel(
            NotificationChannel(
                CHANNEL_SERVICE,
                "로컬 MQTT 연결 상태",
                NotificationManager.IMPORTANCE_LOW
            )
        )

        manager.createNotificationChannel(
            NotificationChannel(
                CHANNEL_ALERT,
                "위험 알림",
                NotificationManager.IMPORTANCE_HIGH
            )
        )
    }

    private fun buildServiceNotification() = NotificationCompat.Builder(this, CHANNEL_SERVICE)
        .setSmallIcon(R.drawable.ic_notification)
        .setContentTitle("AuditoryAssist 로컬 알림 실행 중")
        .setContentText("인터넷이 없어도 MQTT 알림을 수신합니다.")
        .setOngoing(true)
        .build()

    private fun showSystemNotification(title: String, body: String, type: String) {
        if (!canPostNotification()) return

        val intent = Intent(this, MainActivity::class.java)
        val pendingIntent = PendingIntent.getActivity(
            this,
            100,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val notification = NotificationCompat.Builder(this, CHANNEL_ALERT)
            .setSmallIcon(AlertNotificationVisuals.smallIconRes())
            .setLargeIcon(AlertNotificationVisuals.largeIconBitmap(this, type))
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setContentIntent(pendingIntent)
            .setAutoCancel(true)
            .build()

        val manager = getSystemService(NotificationManager::class.java)
        manager.notify(System.currentTimeMillis().toInt(), notification)
    }

    private fun canPostNotification(): Boolean {
        if (Build.VERSION.SDK_INT < 33) return true

        return ActivityCompat.checkSelfPermission(
            this,
            Manifest.permission.POST_NOTIFICATIONS
        ) == PackageManager.PERMISSION_GRANTED
    }

    data class ParsedAlert(
        val type: String,
        val level: String,
        val title: String,
        val body: String,
        val timestampMs: Long
    )

    companion object {
        private const val FOREGROUND_ID = 2001
        private const val CHANNEL_SERVICE = "local_mqtt_service"
        private const val CHANNEL_ALERT = "local_mqtt_alerts"

        private const val RECONNECT_DELAY_MS = 10_000L
        private const val FAILURE_NOTIFICATION_THROTTLE_MS = 60_000L

        fun start(context: Context) {
            val intent = Intent(context, LocalMqttAlertService::class.java)

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, LocalMqttAlertService::class.java))
        }
    }
}
