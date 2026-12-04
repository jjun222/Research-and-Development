package com.example.interfaceui

import android.Manifest
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.text.InputType
import android.util.Log
import android.view.View
import android.widget.EditText
import android.widget.TextView
import android.widget.Toast
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.NotificationManagerCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.isVisible
import androidx.core.view.updatePadding
import com.example.interfaceui.broker.BrokerBootstrap
import com.example.interfaceui.net.CameraRegistryStore
import com.example.interfaceui.service.LocalMqttAlertService
import com.example.interfaceui.service.PushAlertService
import com.example.interfaceui.ui1.CheckActivity
import com.example.interfaceui.ui1.DeviceSelectActivity
import com.example.interfaceui.ui1.LiveVideoActivity
import com.example.interfaceui.ui1.LogActivity
import com.example.interfaceui.ui1.NotificationActivity
import com.example.interfaceui.ui1.SettingActivity
import com.example.interfaceui.ui1.SituationStatusActivity
import com.google.android.material.appbar.MaterialToolbar
import com.google.android.material.dialog.MaterialAlertDialogBuilder

class MainActivity : AppCompatActivity() {
    private val handler = Handler(Looper.getMainLooper())

    private var attached: MqttHelper? = null
    private var waitingSince = 0L
    private var nextProbe = 0L
    private var nextSearch = 0L
    private var searching = false
    private var sawConnection = false

    private lateinit var cameraInfo: TextView
    private lateinit var status: TextView

    private val askPermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) {
        updatePermission()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContentView(R.layout.activity_main)

        cameraInfo = findViewById(R.id.homeCameraInfo)
        status = findViewById(R.id.homeStatus)

        ViewCompat.setOnApplyWindowInsetsListener(
            findViewById<View>(R.id.root)
        ) { view, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or
                    WindowInsetsCompat.Type.displayCutout()
            )
            view.updatePadding(
                left = bars.left,
                top = bars.top,
                right = bars.right,
                bottom = bars.bottom
            )
            insets
        }

        openScreen(R.id.btnMoveNotification, NotificationActivity::class.java)
        openScreen(R.id.homeFire, NotificationActivity::class.java)
        openScreen(R.id.btnMoveCamera, LiveVideoActivity::class.java)
        openScreen(R.id.btnMoveCheck, CheckActivity::class.java)
        openScreen(R.id.btnMoveSetting, SettingActivity::class.java)

        findViewById<View>(R.id.homeSettings).setOnClickListener {
            openNotificationSettings()
        }

        findViewById<MaterialToolbar>(R.id.toolbar).setOnMenuItemClickListener {
            if (it.itemId == R.id.menuDeveloperMode) {
                showAdminLogin()
                true
            } else {
                false
            }
        }

        if (savedInstanceState == null &&
            Build.VERSION.SDK_INT >= 33 &&
            !NotificationManagerCompat.from(this).areNotificationsEnabled()
        ) {
            askPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }

    override fun onStart() {
        super.onStart()
        waitingSince = SystemClock.elapsedRealtime()
        nextSearch = waitingSince + 30_000L

        // 이 서비스가 브로커 탐색, 센서 구독, 로컬 알림, 카메라 URL 수신을 담당한다.
        LocalMqttAlertService.start(applicationContext)
        handler.post(tick)
    }

    override fun onResume() {
        super.onResume()
        updatePermission()
    }

    override fun onStop() {
        handler.removeCallbacks(tick)
        attached = null
        super.onStop()
    }

    private val tick = object : Runnable {
        override fun run() {
            render(SystemClock.elapsedRealtime())
            handler.postDelayed(this, 1_000L)
        }
    }

    private fun render(now: Long) {
        val camera = CameraRegistryStore.snapshot(this)
        val address = camera.lastUrl ?: getString(R.string.camera_no_address)
        val info = getString(R.string.camera_home_info, getString(camera.status), address)
        if (cameraInfo.text.toString() != info) cameraInfo.text = info

        val helper = MqttHelper.instance
        val connected = helper?.isConnected == true

        if (helper != null && connected && attached !== helper) {
            attached = helper
            waitingSince = now
            nextProbe = now
            sawConnection = true

            helper.subscribe(MqttHelper.SERVER_STATUS)
            helper.subscribe("interfaceui/registry/hello/#")
            helper.subscribe("alerts/#")

            runCatching {
                PushAlertService.ensureTokenRegistered(applicationContext)
            }.onFailure {
                Log.w("Home", "FCM token unavailable", it)
            }
        }

        if (!connected) {
            if (attached != null) nextSearch = now + 30_000L
            attached = null

            // 서버 주소가 바뀐 경우 기존 주소 재접속만 반복하지 않도록 다시 탐색한다.
            if (!searching && now >= nextSearch) {
                nextSearch = now + 30_000L
                searching = true
                BrokerBootstrap.prepare(applicationContext) {
                    runOnUiThread { searching = false }
                }
            }
        }

        val last = helper?.lastServerReply ?: 0L
        val fresh = connected && last > 0L && now - last <= 90_000L

        if (helper != null && connected && !fresh && now >= nextProbe) {
            helper.publish(
                topic = "interfaceui/registry/request",
                payload = """{"request":"hello","source":"android_main"}"""
            )
            nextProbe = now + 15_000L
        }

        val label = when {
            fresh -> R.string.home_online
            connected && helper?.serverOffline == true -> R.string.home_silent
            !connected && sawConnection -> R.string.home_disconnected
            now - waitingSince < 10_000L -> R.string.home_checking
            connected -> R.string.home_silent
            else -> R.string.home_disconnected
        }

        val text = getString(label)
        if (status.text.toString() != text) status.text = text

        findViewById<View>(R.id.homeHint).isVisible =
            label == R.string.home_disconnected

        findViewById<View>(R.id.homeFire).isVisible =
            (helper?.recentFireUntil ?: 0L) > now
    }

    private fun updatePermission() {
        val blocked = !NotificationManagerCompat.from(this).areNotificationsEnabled()
        findViewById<View>(R.id.homePermission).isVisible = blocked
        findViewById<View>(R.id.homeSettings).isVisible = blocked
    }

    private fun openNotificationSettings() {
        val details = Intent(
            Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
            Uri.fromParts("package", packageName, null)
        )

        val intent = if (Build.VERSION.SDK_INT >= 26) {
            Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, packageName)
        } else {
            details
        }

        startActivity(
            if (intent.resolveActivity(packageManager) != null) intent else details
        )
    }

    private fun openScreen(id: Int, screen: Class<*>) {
        findViewById<View>(id).setOnClickListener {
            startActivity(Intent(this, screen))
        }
    }

    private fun showAdminLogin() {
        val input = EditText(this).apply {
            setHint(R.string.home_password)
            inputType =
                InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_VARIATION_PASSWORD
            setSingleLine(true)
        }

        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.home_admin)
            .setView(input)
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(android.R.string.ok) { _, _ ->
                if (input.text.toString().trim() == "1234") {
                    showAdminMenu()
                } else {
                    Toast.makeText(
                        this,
                        R.string.home_wrong_password,
                        Toast.LENGTH_SHORT
                    ).show()
                }
            }
            .show()
    }

    private fun showAdminMenu() {
        val screens = listOf(
            LogActivity::class.java,
            WifiSettingsActivity::class.java,
            DeviceSelectActivity::class.java,
            SituationStatusActivity::class.java
        )

        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.home_admin)
            .setItems(R.array.home_admin_menu) { _, index ->
                startActivity(Intent(this, screens[index]))
            }
            .setNegativeButton(android.R.string.cancel, null)
            .show()
    }
}
