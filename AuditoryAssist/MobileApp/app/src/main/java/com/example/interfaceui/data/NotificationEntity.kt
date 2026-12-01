package com.example.interfaceui.data

import androidx.room.Entity
import androidx.room.PrimaryKey

@Entity(tableName = "notifications")
data class NotificationEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0L,
    val title: String,
    val message: String,
    val createdAt: Long = System.currentTimeMillis()
)

@Entity(tableName = "fire_alert_receipts")
data class FireAlertReceipt(
    @PrimaryKey val eventId: String,
    val receivedAt: Long,
    val posted: Boolean = false
)
