package com.example.interfaceui.ui1

import android.os.Bundle
import android.view.View
import androidx.activity.enableEdgeToEdge
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.isInvisible
import androidx.core.view.isVisible
import androidx.core.view.updatePadding
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout
import com.example.interfaceui.R
import com.example.interfaceui.adapter.NotificationAdapter
import com.example.interfaceui.data.AppDatabase
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

class NotificationActivity : AppCompatActivity() {
    private val adapter = NotificationAdapter()
    private val dao by lazy {
        AppDatabase.getDatabase(applicationContext).notificationDao()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContentView(R.layout.activity_notification)

        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.notificationRoot)) { view, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            view.updatePadding(left = bars.left, top = bars.top, right = bars.right, bottom = bars.bottom)
            insets
        }

        val clear = findViewById<View>(R.id.btnClear)
        val empty = findViewById<View>(R.id.tvEmpty)
        val swipeRefresh = findViewById<SwipeRefreshLayout>(R.id.swipeRefresh)
        findViewById<RecyclerView>(R.id.recyclerView).apply {
            layoutManager = LinearLayoutManager(this@NotificationActivity)
            adapter = this@NotificationActivity.adapter
        }

        findViewById<View>(R.id.btnNotificationBack).setOnClickListener {
            onBackPressedDispatcher.onBackPressed()
        }
        clear.setOnClickListener { confirmClear() }
        swipeRefresh.setOnRefreshListener { swipeRefresh.isRefreshing = false }

        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                dao.observeAll().collectLatest { items ->
                    adapter.submit(items)
                    empty.isVisible = items.isEmpty()
                    clear.isInvisible = items.isEmpty()
                    swipeRefresh.isRefreshing = false
                }
            }
        }
    }

    private fun confirmClear() {
        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.cd_clear_notifications)
            .setMessage(R.string.notification_history_clear_confirm)
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(R.string.delete) { _, _ ->
                lifecycleScope.launch { dao.deleteAll() }
            }
            .show()
    }
}
