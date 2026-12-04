package com.example.interfaceui.ui1

import android.content.pm.ActivityInfo
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import android.view.MenuItem
import android.view.View
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.activity.enableEdgeToEdge
import androidx.annotation.StringRes
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.core.view.isVisible
import androidx.core.view.updatePadding
import androidx.lifecycle.lifecycleScope
import com.example.interfaceui.MqttHelper
import com.example.interfaceui.R
import com.example.interfaceui.broker.BrokerBootstrap
import com.example.interfaceui.net.CameraRegistryStore
import com.example.interfaceui.net.MjpegReader
import com.example.interfaceui.util.setupToolbarBack
import com.google.android.material.appbar.MaterialToolbar
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.IOException

class LiveVideoActivity : AppCompatActivity() {
    private lateinit var frame: ImageView
    private lateinit var videoCard: View
    private lateinit var preview: View
    private lateinit var previewFrame: FrameLayout
    private lateinit var fullscreenPanel: FrameLayout
    private lateinit var fullscreenStatus: TextView
    private lateinit var fullscreenAction: MenuItem
    private lateinit var status: TextView
    private lateinit var help: TextView
    private lateinit var progress: View
    private lateinit var retry: View

    private val handler = Handler(Looper.getMainLooper())
    private var target: String? = null
    private var reader: MjpegReader? = null
    private var job: Job? = null
    private var retryAfter = 0L
    private var nextDiscovery = 0L
    private var discovering = false
    private var playbackFailed = false
    private var renderedState = 0
    private var fullscreenActive = false

    private val fullscreenBackCallback = object : OnBackPressedCallback(false) {
        override fun handleOnBackPressed() {
            setFullscreen(false)
        }
    }

    private val tick = object : Runnable {
        override fun run() {
            refresh()
            handler.postDelayed(this, 500L)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContentView(R.layout.activity_live_video)
        setupToolbarBack()
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        frame = findViewById(R.id.imgFrame)
        videoCard = findViewById(R.id.videoCard)
        preview = findViewById(R.id.cameraPreview)
        previewFrame = findViewById(R.id.cameraPreviewFrame)
        fullscreenPanel = findViewById(R.id.cameraFullscreen)
        fullscreenStatus = findViewById(R.id.tvFullscreenStatus)
        status = findViewById(R.id.tvStatus)
        help = findViewById(R.id.tvCameraHelp)
        progress = findViewById(R.id.cameraProgress)
        retry = findViewById(R.id.btnReconnect)
        retry.setOnClickListener { refresh(force = true) }

        val toolbar = findViewById<MaterialToolbar>(R.id.toolbar)
        fullscreenAction = toolbar.menu.add(R.string.camera_fullscreen)
        fullscreenAction.setIcon(R.drawable.ic_fullscreen_24)
        fullscreenAction.setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS)
        fullscreenAction.isVisible = false
        fullscreenAction.setOnMenuItemClickListener {
            setFullscreen(true)
            true
        }

        onBackPressedDispatcher.addCallback(this, fullscreenBackCallback)
        findViewById<View>(R.id.btnFullscreenBack).setOnClickListener { setFullscreen(false) }

        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.liveRoot)) { _, insets ->
            val cutoutType = WindowInsetsCompat.Type.displayCutout()
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or cutoutType)
            val cutout = insets.getInsetsIgnoringVisibility(cutoutType)
            preview.updatePadding(
                left = bars.left, top = bars.top, right = bars.right, bottom = bars.bottom
            )
            fullscreenPanel.updatePadding(
                left = cutout.left, top = cutout.top, right = cutout.right, bottom = cutout.bottom
            )
            insets
        }

        if (savedInstanceState?.getBoolean(STATE_FULLSCREEN) == true) setFullscreen(true)
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putBoolean(STATE_FULLSCREEN, fullscreenActive)
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus && fullscreenActive) updateSystemBars()
    }

    private fun setFullscreen(enabled: Boolean) {
        if (fullscreenActive == enabled) return
        fullscreenActive = enabled

        // 현재 프레임과 스트림을 그대로 두고 ImageView의 위치만 바꾼다.
        val previousParent = if (enabled) previewFrame else fullscreenPanel
        val nextParent = if (enabled) fullscreenPanel else previewFrame
        previousParent.removeView(frame)
        nextParent.addView(frame, 0)

        preview.isVisible = !enabled
        fullscreenPanel.isVisible = enabled
        fullscreenBackCallback.isEnabled = enabled
        requestedOrientation = if (enabled) {
            ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        } else {
            ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
        }
        updateSystemBars()
    }

    private fun updateSystemBars() {
        val controller = WindowCompat.getInsetsController(window, window.decorView)
        val bars = WindowInsetsCompat.Type.systemBars()
        if (fullscreenActive) {
            controller.systemBarsBehavior =
                WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            controller.hide(bars)
        } else {
            controller.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_DEFAULT
            controller.show(bars)
        }
    }

    override fun onStart() {
        super.onStart()
        nextDiscovery = SystemClock.elapsedRealtime() + 30_000L
        tick.run()
    }

    override fun onStop() {
        handler.removeCallbacks(tick)
        target = null
        playbackFailed = false
        stopReader()
        super.onStop()
    }

    private fun refresh(force: Boolean = false) {
        val now = SystemClock.elapsedRealtime()
        val brokerConnected = MqttHelper.instance?.isConnected == true
        if (brokerConnected) {
            nextDiscovery = now + 30_000L
        } else if (!discovering && now >= nextDiscovery) {
            discovering = true
            nextDiscovery = now + 30_000L
            BrokerBootstrap.prepare(applicationContext) {
                runOnUiThread { discovering = false }
            }
        }

        val camera = CameraRegistryStore.snapshot(this)
        val url = camera.playableUrl
        if (url != target || force) {
            if (url != target) playbackFailed = false
            stopReader()
            target = url
            retryAfter = 0L
        }

        if (url == null) {
            showState(if (brokerConnected) camera.status else R.string.camera_no_broker)
        } else if (reader == null && now >= retryAfter) {
            startReader(url)
        }
    }

    private fun showState(@StringRes message: Int) {
        if (renderedState == message) return
        renderedState = message

        val playing = message == R.string.camera_playing
        status.setText(message)
        fullscreenStatus.setText(message)
        fullscreenStatus.isVisible = !playing
        fullscreenAction.isVisible = playing
        retry.isVisible = message == R.string.camera_retrying
        val hint = when (message) {
            R.string.camera_no_broker -> R.string.camera_wifi_help
            R.string.camera_wait_registry, R.string.camera_wait_status, R.string.camera_offline ->
                R.string.camera_power_help
            R.string.camera_retrying -> R.string.camera_retry_help
            else -> 0
        }
        if (hint != 0) help.setText(hint)
        help.isVisible = hint != 0
        progress.isVisible = !playing && message != R.string.camera_offline
        videoCard.isVisible = playing
    }

    private fun stopReader() {
        val old = reader
        reader = null
        old?.cancel()
        job?.cancel()
        job = null
        frame.setImageDrawable(null)
    }

    private fun startReader(url: String) {
        val active = MjpegReader(url)
        reader = active
        showState(if (playbackFailed) R.string.camera_retrying else R.string.camera_connecting)
        job = lifecycleScope.launch {
            try {
                withContext(Dispatchers.IO) {
                    active.read { image ->
                        withContext(Dispatchers.Main.immediate) {
                            if (reader === active) {
                                frame.setImageBitmap(image)
                                if (renderedState != R.string.camera_playing) {
                                    playbackFailed = false
                                    showState(R.string.camera_playing)
                                }
                            }
                        }
                    }
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: IOException) {
                if (reader === active) Log.w("FireCamera", "MJPEG 수신 실패", failure)
            } finally {
                if (reader === active) {
                    reader = null
                    frame.setImageDrawable(null)
                    playbackFailed = true
                    retryAfter = SystemClock.elapsedRealtime() + 3_000L
                    showState(R.string.camera_retrying)
                }
            }
        }
    }

    private companion object {
        const val STATE_FULLSCREEN = "camera_fullscreen"
    }
}
