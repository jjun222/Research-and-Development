package com.example.interfaceui.adapter

import android.content.res.ColorStateList
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.TextView
import androidx.core.content.ContextCompat
import androidx.core.view.isVisible
import androidx.recyclerview.widget.RecyclerView
import com.example.interfaceui.R
import com.example.interfaceui.data.NotificationEntity
import com.example.interfaceui.util.AlertNotificationVisuals
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class NotificationAdapter : RecyclerView.Adapter<NotificationAdapter.VH>() {

    private val items = mutableListOf<NotificationEntity>()

    class VH(itemView: View) : RecyclerView.ViewHolder(itemView) {
        private val icon: ImageView = itemView.findViewById(R.id.ivAlertIcon)
        private val kind: TextView = itemView.findViewById(R.id.tvAlertKind)
        private val title: TextView = itemView.findViewById(R.id.tvTitle)
        private val message: TextView = itemView.findViewById(R.id.tvMessage)
        private val time: TextView = itemView.findViewById(R.id.tvTime)

        private val formatter = SimpleDateFormat(
            "yyyy-MM-dd HH:mm:ss",
            Locale.KOREA
        )

        fun bind(item: NotificationEntity) {
            val type = AlertNotificationVisuals.resolveType(
                explicitType = null,
                title = item.title,
                body = item.message
            )
            val context = itemView.context
            val iconRes = AlertNotificationVisuals.largeIconRes(type)
            val label = context.getString(kindLabel(type))
            val titleType = AlertNotificationVisuals.resolveType(null, item.title, null)

            icon.setImageResource(iconRes)
            icon.imageTintList = if (iconRes == R.drawable.ic_notification) {
                ColorStateList.valueOf(ContextCompat.getColor(context, R.color.notification_history_bell_tint))
            } else {
                null
            }
            kind.text = label
            kind.isVisible = type != titleType && item.title.isNotBlank()
            title.text = item.title.ifBlank { label }
            message.text = item.message
            message.isVisible = item.message.isNotBlank()
            time.text = formatter.format(Date(item.createdAt))
        }

        private fun kindLabel(type: String): Int = when (type) {
            "fire_confirmed", "fire_alert" -> R.string.notification_history_fire
            "ai_fire" -> R.string.notification_history_ai
            "flame" -> R.string.notification_history_flame
            "gas" -> R.string.notification_history_gas
            "co" -> R.string.notification_history_co
            "water" -> R.string.notification_history_water
            "doorbell" -> R.string.notification_history_doorbell
            else -> R.string.notification_history_general
        }
    }

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
        val view = LayoutInflater.from(parent.context)
            .inflate(R.layout.item_notification, parent, false)
        return VH(view)
    }

    override fun onBindViewHolder(holder: VH, position: Int) {
        holder.bind(items[position])
    }

    override fun getItemCount(): Int = items.size

    fun submit(newItems: List<NotificationEntity>) {
        items.clear()
        items.addAll(newItems)
        notifyDataSetChanged()
    }

    fun add(item: NotificationEntity) {
        items.add(0, item)
        notifyItemInserted(0)
    }

    fun clear() {
        val size = items.size
        items.clear()
        if (size > 0) notifyItemRangeRemoved(0, size)
    }
}
