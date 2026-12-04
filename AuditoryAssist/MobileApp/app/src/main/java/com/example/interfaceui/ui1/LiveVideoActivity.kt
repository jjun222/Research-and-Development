package com.example.interfaceui.ui1

import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import android.view.View
import android.view.WindowManager
import android.widget.ImageView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.example.interfaceui.MqttHelper
import com.example.interfaceui.R
import com.example.interfaceui.broker.BrokerBootstrap
import com.example.interfaceui.net.CameraRegistryStore
import com.example.interfaceui.net.MjpegReader
import com.example.interfaceui.util.setupToolbarBack
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.IOException

class LiveVideoActivity : AppCompatActivity() {
    private lateinit var frame: ImageView
    private lateinit var status: TextView
    private lateinit var fps: TextView
    private lateinit var retry: View
    private val handler = Handler(Looper.getMainLooper())
    private var target: String? = null
    private var reader: MjpegReader? = null
    private var job: Job? = null
    private var retryAfter = 0L
    private var nextDiscovery = 0L
    private var discovering = false

    private val tick = object : Runnable {
        override fun run() {
            refresh()
            handler.postDelayed(this, 500L)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_live_video)
        setupToolbarBack(titleText = getString(R.string.camera_button))
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        frame = findViewById(R.id.imgFrame)
        status = findViewById(R.id.tvStatus)
        fps = findViewById(R.id.tvFps)
        retry = findViewById(R.id.btnReconnect)
        retry.setOnClickListener { refresh(force = true) }
    }

    override fun onStart() {
        super.onStart()
        nextDiscovery = SystemClock.elapsedRealtime() + 30_000L
        tick.run()
    }

    override fun onStop() {
        handler.removeCallbacks(tick)
        target = null
        stopReader()
        super.onStop()
    }

    private fun refresh(force: Boolean = false) {
        val now = SystemClock.elapsedRealtime()
        if (MqttHelper.instance?.isConnected == true) {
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
            stopReader()
            target = url
            retryAfter = 0L
        }
        retry.isEnabled = url != null
        if (url == null) {
            status.setText(camera.status)
        } else if (reader == null && now >= retryAfter) {
            startReader(url)
        }
    }

    private fun stopReader() {
        val old = reader
        reader = null
        old?.cancel()
        job?.cancel()
        job = null
        frame.setImageDrawable(null)
        fps.visibility = View.GONE
    }

    private fun startReader(url: String) {
        val active = MjpegReader(url)
        reader = active
        status.setText(R.string.camera_connecting)
        job = lifecycleScope.launch {
            var firstFrameAt = 0L
            var frames = 0
            try {
                withContext(Dispatchers.IO) {
                    active.read { image ->
                        withContext(Dispatchers.Main.immediate) {
                            if (reader === active) {
                                frame.setImageBitmap(image)
                                val now = SystemClock.elapsedRealtime()
                                if (firstFrameAt == 0L) {
                                    status.setText(R.string.camera_playing)
                                    firstFrameAt = now
                                } else {
                                    frames++
                                    val elapsed = now - firstFrameAt
                                    if (elapsed >= 1_000L) {
                                        fps.text = getString(R.string.camera_fps, frames * 1000.0 / elapsed)
                                        fps.visibility = View.VISIBLE
                                        firstFrameAt = now
                                        frames = 0
                                    }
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
                    fps.visibility = View.GONE
                    status.setText(R.string.camera_retrying)
                    retryAfter = SystemClock.elapsedRealtime() + 3_000L
                }
            }
        }
    }
}
