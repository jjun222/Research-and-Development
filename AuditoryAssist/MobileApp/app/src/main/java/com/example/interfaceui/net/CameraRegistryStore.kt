package com.example.interfaceui.net

import android.content.Context
import android.os.SystemClock
import android.util.Log
import com.example.interfaceui.MqttHelper
import com.example.interfaceui.R
import com.example.interfaceui.broker.BrokerPrefs
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import org.json.JSONObject

object CameraRegistryStore {
    private const val ID = "AI_D_fire"
    private const val HELLO = "interfaceui/registry/hello/$ID"
    private const val STATUS = "interfaceui/status/publisher/$ID"
    private const val PREFS = "fire_camera_last_url"
    private const val STATUS_TIMEOUT_MS = 45_000L

    data class Snapshot(val lastUrl: String?, val playableUrl: String?, val status: Int)

    private var session: Any? = null
    private var currentUrl: String? = null
    private var online: Boolean? = null
    private var lastStatusAt = 0L

    private fun useSession(token: Any) {
        if (session === token) return
        session = token
        currentUrl = null
        online = null
        lastStatusAt = 0L
    }

    @Synchronized
    fun handleMqttMessage(context: Context, topic: String, payload: String): Boolean {
        if (topic != HELLO && topic != STATUS) return false
        val data = runCatching { JSONObject(payload) }.getOrNull() ?: return true
        if (data.has("device_id") && data.optString("device_id") != ID) return true
        val helper = MqttHelper.instance ?: return true
        useSession(helper.cameraSession)

        if (topic == STATUS) {
            online = when (data.optString("status")) {
                "online" -> true
                "offline" -> false
                else -> return true
            }
            lastStatusAt = SystemClock.elapsedRealtime()
            if (online == false) {
                currentUrl = null
                return true
            }
        }

        val raw = data.optString("video_url").trim()
        if (!raw.startsWith("http://", true) && !raw.startsWith("https://", true)) return true
        val url = raw.toHttpUrlOrNull() ?: return true
        if (url.username.isNotEmpty() || url.password.isNotEmpty()) return true
        if (currentUrl != raw) {
            currentUrl = raw
            val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            prefs.edit().putString(helper.currentServerUri, raw).apply()
            Log.d("FireCamera", "주소 수신: ${data.optString("name", ID)} ($ID)")
        }
        return true
    }

    @Synchronized
    fun snapshot(context: Context): Snapshot {
        val helper = MqttHelper.instance
        if (helper != null) useSession(helper.cameraSession)
        val broker = helper?.currentServerUri ?: BrokerPrefs.getBrokerUriOrNull(context)
        val last = currentUrl ?: broker?.let {
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(it, null)
        }
        val status = when {
            helper?.isConnected != true ->
                if (last == null) R.string.camera_wait_registry else R.string.camera_no_broker
            online == false -> R.string.camera_offline
            currentUrl == null -> R.string.camera_wait_registry
            online != true || SystemClock.elapsedRealtime() - lastStatusAt > STATUS_TIMEOUT_MS ->
                R.string.camera_wait_status
            else -> R.string.camera_online
        }
        return Snapshot(last, currentUrl.takeIf { status == R.string.camera_online }, status)
    }
}
