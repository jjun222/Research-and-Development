package com.example.interfaceui

import android.content.Context
import android.os.SystemClock
import android.util.Log
import info.mqtt.android.service.MqttAndroidClient
import org.eclipse.paho.client.mqttv3.*
import org.json.JSONObject
import java.util.concurrent.CopyOnWriteArraySet

class MqttHelper private constructor(
    context: Context,
    val currentServerUri: String,
    clientId: String
) {
    private val client = MqttAndroidClient(
        context.applicationContext,
        currentServerUri,
        clientId
    )

    private val listeners = CopyOnWriteArraySet<(String, String) -> Unit>()
    private val topics = CopyOnWriteArraySet<Pair<String, Int>>()

    var messageListener: ((String, String) -> Unit)? = null

    val isConnected: Boolean
        get() = runCatching { client.isConnected }.getOrDefault(false)

    @Volatile
    var lastServerReply: Long = 0L
        private set

    @Volatile
    var serverOffline = false
        private set

    @Volatile
    var recentFireUntil: Long = 0L
        private set

    // 같은 브로커로 자동 재접속해도 이전 세션의 카메라 상태를 재사용하지 않는다.
    @Volatile
    var cameraSession = Any()
        private set

    private val waiters = mutableListOf<(Throwable?) -> Unit>()

    private val options = MqttConnectOptions().apply {
        isAutomaticReconnect = true
        isCleanSession = false
        connectionTimeout = 10
        keepAliveInterval = 30
        setWill(
            "clients/$clientId/lwt",
            "offline".toByteArray(),
            1,
            true
        )
    }

    init {
        client.setCallback(object : MqttCallbackExtended {
            override fun connectComplete(reconnect: Boolean, serverURI: String?) {
                Log.d(TAG, "MQTT connected: reconnect=$reconnect, uri=$serverURI")
                topics.forEach { (topic, qos) ->
                    subscribeNow(topic, qos)
                }
            }

            override fun connectionLost(cause: Throwable?) {
                cameraSession = Any()
                lastServerReply = 0L
                serverOffline = false
                Log.w(TAG, "MQTT connection lost", cause)
            }

            override fun messageArrived(topic: String?, message: MqttMessage?) {
                if (topic == null || message == null || instance !== this@MqttHelper) return

                val body = message.toString()
                updateHomeStatus(topic, body, message.isRetained)

                listeners.forEach { callback ->
                    runCatching { callback(topic, body) }
                        .onFailure { Log.w(TAG, "Listener failed: $topic", it) }
                }

                messageListener?.invoke(topic, body)
            }

            override fun deliveryComplete(token: IMqttDeliveryToken?) = Unit
        })
    }

    private fun updateHomeStatus(topic: String, body: String, retained: Boolean) {
        // 구독 직후 다시 전달된 과거 상태로 현재 연결을 확정하지 않는다.
        if (retained) return
        if (topic != SERVER_HELLO && topic != SERVER_STATUS && topic != FIRE) return

        val data = runCatching { JSONObject(body) }.getOrNull() ?: return
        val now = SystemClock.elapsedRealtime()

        if (topic == FIRE) {
            if (data.optString("type") != "fire_confirmed") return

            val age = System.currentTimeMillis() - data.optLong("ts_ms")
            if (age in -5_000L..60_000L) {
                recentFireUntil = now + 60_000L - age.coerceAtLeast(0L)
            }
            return
        }

        if (data.optString("id") != "server") return

        if (topic == SERVER_STATUS && data.optString("status") == "offline") {
            // 서버의 Last Will에는 서버 시작 시각이 들어갈 수 있다.
            // 실제 전달된 offline 메시지는 ts_ms의 나이로 무시하지 않는다.
            serverOffline = true
            lastServerReply = 0L
        } else if (topic == SERVER_HELLO || data.optString("status") == "online") {
            val age = System.currentTimeMillis() - data.optLong("ts_ms")
            if (age in -5_000L..90_000L) {
                lastServerReply = now - age.coerceAtLeast(0L)
                serverOffline = false
            }
        }
    }

    fun addMessageListener(callback: (String, String) -> Unit) {
        listeners.add(callback)
    }

    fun removeMessageListener(callback: (String, String) -> Unit) {
        listeners.remove(callback)
    }

    fun connect(
        onConnected: (() -> Unit)? = null,
        onError: ((Throwable) -> Unit)? = null
    ) {
        // 여러 화면이 동시에 연결을 요청해도 같은 연결 시도의 결과를 받는다.
        val ready = synchronized(waiters) {
            if (isConnected) {
                true
            } else {
                waiters.add { error ->
                    if (error == null) onConnected?.invoke()
                    else onError?.invoke(error)
                }
                if (waiters.size > 1) return
                false
            }
        }

        if (ready) {
            onConnected?.invoke()
            return
        }

        try {
            client.connect(options, null, object : IMqttActionListener {
                override fun onSuccess(asyncActionToken: IMqttToken?) {
                    finishConnect(null)
                }

                override fun onFailure(
                    asyncActionToken: IMqttToken?,
                    exception: Throwable?
                ) {
                    finishConnect(exception ?: IllegalStateException("MQTT connection failed"))
                }
            })
        } catch (e: Exception) {
            finishConnect(e)
        }
    }

    private fun finishConnect(error: Throwable?) {
        val callbacks = synchronized(waiters) {
            waiters.toList().also { waiters.clear() }
        }

        callbacks.forEach { callback ->
            runCatching { callback(error) }
                .onFailure { Log.e(TAG, "Connection callback failed", it) }
        }
    }

    fun publish(
        topic: String,
        payload: String,
        qos: Int = 1,
        retain: Boolean = false
    ): Boolean {
        if (!isConnected) return false

        return try {
            val message = MqttMessage(payload.toByteArray(Charsets.UTF_8))
            message.qos = qos
            message.isRetained = retain
            client.publish(topic, message)
            true
        } catch (e: Exception) {
            Log.e(TAG, "Publish failed: $topic", e)
            false
        }
    }

    fun subscribe(topic: String, qos: Int = 1, onResult: ((Boolean) -> Unit)? = null) {
        topics.add(topic to qos)
        if (isConnected) subscribeNow(topic, qos, onResult)
        else onResult?.invoke(false)
    }

    private fun subscribeNow(topic: String, qos: Int, onResult: ((Boolean) -> Unit)? = null) {
        try {
            client.subscribe(topic, qos, null, object : IMqttActionListener {
                override fun onSuccess(asyncActionToken: IMqttToken?) {
                    if (onResult == null) return
                    val granted = runCatching {
                        asyncActionToken?.grantedQos?.firstOrNull()
                    }.getOrNull()
                    onResult(granted == null || granted in 0..2)
                }

                override fun onFailure(asyncActionToken: IMqttToken?, exception: Throwable?) {
                    Log.w(TAG, "Subscribe failed: $topic", exception)
                    onResult?.invoke(false)
                }
            })
        } catch (e: Exception) {
            Log.w(TAG, "Subscribe failed: $topic", e)
            onResult?.invoke(false)
        }
    }

    fun disconnect() {
        cameraSession = Any()
        lastServerReply = 0L
        serverOffline = false
        if (isConnected) {
            runCatching { client.disconnect() }
                .onFailure { Log.w(TAG, "Disconnect failed", it) }
        }
    }

    companion object {
        private const val TAG = "MqttHelper"

        const val SERVER_HELLO = "interfaceui/registry/hello/server"
        const val SERVER_STATUS = "interfaceui/status/server"
        const val FIRE = "alerts/fire_confirmed"

        @Volatile
        var instance: MqttHelper? = null
            private set

        @Synchronized
        fun init(
            context: Context,
            serverUri: String,
            clientId: String = "android-" + System.currentTimeMillis()
        ): MqttHelper {
            require(serverUri.startsWith("tcp://"))
            return instance ?: MqttHelper(context, serverUri, clientId).also {
                instance = it
            }
        }

        @Synchronized
        fun switchServer(
            context: Context,
            serverUri: String,
            clientId: String = "android-" + System.currentTimeMillis()
        ): MqttHelper {
            require(serverUri.startsWith("tcp://"))

            val old = instance
            if (old?.currentServerUri == serverUri) return old

            val next = MqttHelper(context, serverUri, clientId)
            if (old != null) {
                next.messageListener = old.messageListener
                next.listeners.addAll(old.listeners)
                next.topics.addAll(old.topics)
                old.disconnect()
            }

            instance = next
            return next
        }

        fun connectOnly(
            context: Context,
            serverUri: String? = null,
            clientId: String = "android-" + System.currentTimeMillis(),
            onConnected: (Boolean) -> Unit = {},
            onError: ((Throwable) -> Unit)? = null
        ) {
            val uri = serverUri ?: instance?.currentServerUri
            if (uri.isNullOrBlank()) {
                onError?.invoke(IllegalStateException("MQTT Broker URI가 없습니다."))
                onConnected(false)
                return
            }

            switchServer(context, uri, clientId).connect(
                onConnected = { onConnected(true) },
                onError = { error ->
                    onError?.invoke(error)
                    onConnected(false)
                }
            )
        }
    }
}
