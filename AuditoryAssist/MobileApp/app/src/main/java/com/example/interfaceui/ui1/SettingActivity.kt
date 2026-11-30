package com.example.interfaceui.ui1

import android.graphics.Color
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.View
import android.widget.ArrayAdapter
import android.widget.SeekBar
import android.widget.Spinner
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.widget.doOnTextChanged
import com.example.interfaceui.MqttHelper
import com.example.interfaceui.R
import com.example.interfaceui.alias.DeviceAlias
import com.example.interfaceui.broker.BrokerBootstrap
import com.example.interfaceui.data.DevicePrefs
import com.example.interfaceui.util.setupToolbarBack
import com.google.android.material.button.MaterialButton
import com.google.android.material.textfield.TextInputEditText
import com.google.android.material.textfield.TextInputLayout
import org.json.JSONObject
import yuku.ambilwarna.AmbilWarnaDialog
import java.util.Locale
import java.util.UUID

class SettingActivity : AppCompatActivity() {
    private data class Lamp(val id: String?, val label: String) {
        override fun toString() = label
    }

    private data class Change(val id: String, val payload: String) {
        var devices: List<String>? = null
        val replies = mutableMapOf<String, String>()
    }

    private val ui = Handler(Looper.getMainLooper())
    private val prefs by lazy { getSharedPreferences("setting_prefs", MODE_PRIVATE) }
    private lateinit var lamps: Spinner
    private lateinit var hex: TextInputEditText
    private lateinit var hexInput: TextInputLayout
    private lateinit var brightness: SeekBar
    private lateinit var brightnessLabel: TextView
    private lateinit var preview: View
    private lateinit var status: TextView
    private lateinit var apply: MaterialButton
    private lateinit var inputs: List<View>
    private var change: Change? = null
    private var source: MqttHelper? = null
    private var deadline: Runnable? = null

    private val listener: (String, String) -> Unit = { topic, body ->
        if (topic == RESULT_TOPIC) ui.post { receiveResult(body) }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_setting)
        setupToolbarBack(titleText = getString(R.string.mood_title))

        lamps = findViewById(R.id.deviceSpinner)
        hex = findViewById(R.id.tvHex)
        hexInput = findViewById(R.id.moodHexInput)
        brightness = findViewById(R.id.sbBrightness)
        brightnessLabel = findViewById(R.id.tvBrightnessLabel)
        preview = findViewById(R.id.colorPreview)
        status = findViewById(R.id.moodResult)
        apply = findViewById(R.id.btnApply)

        val options = DeviceAlias.allowedIds()
            .filter { it.startsWith("Neopixel_") }
            .sorted()
            .map { Lamp(it, DeviceAlias.resolve(this, it, it)) } +
            Lamp(null, getString(R.string.mood_all_lamps))
        lamps.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_item, options).apply {
            setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
        }
        val previous = prefs.getString("mood_target", null) ?: DevicePrefs.getSelected(this)
        val index = options.indexOfFirst { (it.id ?: ALL) == previous }
        lamps.setSelection(index.coerceAtLeast(0))

        setColor(prefs.getInt("last_color", Color.WHITE))
        brightness.progress = (prefs.getInt("last_brightness", 255).coerceIn(0, 255) * 100 + 127) / 255
        updatePreview()

        hex.doOnTextChanged { _, _, _, _ ->
            hexInput.error = null
            updatePreview()
            if (change == null) status.setText(R.string.mood_ready)
        }
        brightness.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(bar: SeekBar?, value: Int, fromUser: Boolean) {
                updatePreview()
                if (fromUser && change == null) status.setText(R.string.mood_ready)
            }
            override fun onStartTrackingTouch(bar: SeekBar?) = Unit
            override fun onStopTrackingTouch(bar: SeekBar?) = Unit
        })

        val presets = mapOf(
            R.id.chipWhite to "#FFFFFF", R.id.chipRed to "#FF0000",
            R.id.chipGreen to "#00FF00", R.id.chipBlue to "#0000FF",
            R.id.chipYellow to "#FFFF00", R.id.chipPurple to "#8000FF"
        )
        presets.forEach { (id, color) ->
            findViewById<View>(id).setOnClickListener { setColor(Color.parseColor(color)) }
        }
        val colorPicker = findViewById<View>(R.id.btnPickColor)
        inputs = listOf(lamps, hex, brightness, colorPicker) + presets.keys.map { findViewById<View>(it) }
        colorPicker.setOnClickListener {
            val selected = colorCode()?.let { Color.parseColor(it) } ?: Color.WHITE
            AmbilWarnaDialog(this, selected, object : AmbilWarnaDialog.OnAmbilWarnaListener {
                override fun onCancel(dialog: AmbilWarnaDialog) = Unit
                override fun onOk(dialog: AmbilWarnaDialog, color: Int) = setColor(color)
            }).show()
        }
        apply.setOnClickListener { applyMood() }
    }

    override fun onStop() {
        clearRequest()
        status.setText(R.string.mood_ready)
        super.onStop()
    }

    private fun setColor(color: Int) {
        hex.setText(String.format(Locale.ROOT, "#%06X", color and 0xFFFFFF))
    }

    private fun colorCode(): String? {
        val text = hex.text?.toString().orEmpty().trim().removePrefix("#").uppercase(Locale.ROOT)
        val expanded = if (text.length == 3) text.map { "$it$it" }.joinToString("") else text
        return expanded.takeIf { it.matches(Regex("[0-9A-F]{6}")) }?.let { "#$it" }
    }

    private fun brightnessByte() = (brightness.progress * 255 + 50) / 100

    private fun updatePreview() {
        brightnessLabel.text = getString(R.string.mood_brightness, brightness.progress)
        val code = colorCode()
        preview.setBackgroundColor(code?.let { Color.parseColor(it) } ?: Color.TRANSPARENT)
        preview.visibility = if (code == null) View.INVISIBLE else View.VISIBLE
        preview.alpha = brightness.progress / 100f
    }

    private fun applyMood() {
        if (change != null) return
        val selected = lamps.selectedItem as? Lamp ?: return
        val color = colorCode()
        if (color == null) {
            hexInput.error = getString(R.string.mood_bad_color)
            hex.requestFocus()
            return
        }
        val level = brightnessByte()
        prefs.edit().putInt("last_color", Color.parseColor(color))
            .putInt("last_brightness", level).putString("mood_target", selected.id ?: ALL).apply()

        val id = UUID.randomUUID().toString()
        val payload = JSONObject().put("command", "set_mood").put("request_id", id)
            .put("color", color).put("brightness", level)
        selected.id?.let { payload.put("target", it) }
        val request = Change(id, payload.toString())
        change = request
        apply.isEnabled = false
        inputs.forEach { it.isEnabled = false }
        status.setText(R.string.mood_wait_server)

        deadline = Runnable { if (change === request) finishAtTimeout(request) }
            .also { ui.postDelayed(it, 15_000L) }

        val connected = MqttHelper.instance?.takeIf { it.isConnected }
        if (connected != null) {
            send(connected, request)
        } else {
            BrokerBootstrap.prepare(applicationContext) { result ->
                ui.post {
                    if (change !== request) return@post
                    val helper = MqttHelper.instance?.takeIf { result.connected && it.isConnected }
                    if (helper == null) finishWith(R.string.mood_disconnected)
                    else send(helper, request)
                }
            }
        }
    }

    private fun send(helper: MqttHelper, request: Change) {
        source = helper
        helper.addMessageListener(listener)
        helper.subscribe(RESULT_TOPIC, qos = 1) { subscribed ->
            ui.post {
                if (change !== request) return@post
                if (MqttHelper.instance !== helper || !helper.isConnected) {
                    finishWith(R.string.mood_disconnected)
                } else if (!subscribed) {
                    finishWith(R.string.mood_subscription_failed)
                } else if (!helper.publish(COMMAND_TOPIC, request.payload, qos = 1, retain = false)) {
                    finishWith(R.string.mood_send_failed)
                }
            }
        }
    }

    private fun receiveResult(body: String) {
        val request = change ?: return
        if (source !== MqttHelper.instance) return
        val data = runCatching { JSONObject(body) }.getOrNull() ?: return
        if (data.optString("request_id") != request.id) return

        val result = data.optString("status")
        val id = data.optString("device_id")
        when {
            result == "forwarding" -> {
                val list = data.optJSONArray("devices") ?: return
                request.devices = (0 until list.length()).map { list.optString(it) }
                    .filter { it.isNotBlank() }.distinct()
                status.setText(R.string.mood_wait_lamp)
            }
            id.isNotBlank() && result in DEVICE_RESULTS -> request.replies[id] = result
            result == "blocked_fire" -> return finishWith(R.string.mood_fire)
            result == "invalid_device" -> return finishWith(R.string.mood_bad_device)
            result == "invalid_setting" -> return finishWith(R.string.mood_bad_setting)
        }
        val devices = request.devices ?: return
        if (devices.isNotEmpty() && devices.all { request.replies.containsKey(it) }) {
            finishDeviceResults(request, devices)
        }
    }

    private fun finishAtTimeout(request: Change) {
        val devices = request.devices
        when {
            devices != null && devices.isNotEmpty() -> finishDeviceResults(request, devices)
            MqttHelper.instance?.isConnected != true -> finishWith(R.string.mood_disconnected)
            else -> finishWith(R.string.mood_no_server_reply)
        }
    }

    private fun finishDeviceResults(request: Change, devices: List<String>) {
        val messages = devices.map { id ->
            val name = DeviceAlias.resolve(this, id, id)
            val message = when (request.replies[id]) {
                "applied" -> R.string.mood_applied
                "blocked_fire" -> R.string.mood_fire
                "send_failed" -> R.string.mood_send_failed
                "write_failed" -> R.string.mood_write_failed
                "invalid_setting" -> R.string.mood_bad_setting
                else -> R.string.mood_no_lamp_reply
            }
            getString(R.string.mood_device_result, name, getString(message))
        }
        status.text = messages.joinToString("\n")
        clearRequest()
    }

    private fun finishWith(message: Int) {
        status.setText(message)
        clearRequest()
    }

    private fun clearRequest() {
        deadline?.let { ui.removeCallbacks(it) }
        deadline = null
        source?.removeMessageListener(listener)
        MqttHelper.instance?.removeMessageListener(listener)
        source = null
        change = null
        apply.isEnabled = true
        inputs.forEach { it.isEnabled = true }
    }

    companion object {
        private const val ALL = "all"
        private const val COMMAND_TOPIC = "interfaceui/commands/mood"
        private const val RESULT_TOPIC = "interfaceui/commands/mood/result"
        private val DEVICE_RESULTS = setOf("applied", "blocked_fire", "send_failed", "write_failed", "invalid_setting")
    }
}
