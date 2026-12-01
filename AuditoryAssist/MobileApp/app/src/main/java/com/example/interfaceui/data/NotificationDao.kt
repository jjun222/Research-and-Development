package com.example.interfaceui.data

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import kotlinx.coroutines.flow.Flow

@Dao
interface NotificationDao {

    @Query("SELECT * FROM notifications ORDER BY createdAt DESC, id DESC")
    fun observeAll(): Flow<List<NotificationEntity>>

    @Query("SELECT * FROM notifications ORDER BY createdAt DESC, id DESC")
    suspend fun getAll(): List<NotificationEntity>

    @Insert
    suspend fun insert(entity: NotificationEntity): Long

    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insertFireReceipt(receipt: FireAlertReceipt): Long

    @Query("SELECT posted FROM fire_alert_receipts WHERE eventId = :eventId")
    suspend fun wasFireAlertPosted(eventId: String): Boolean

    @Query("UPDATE fire_alert_receipts SET posted = 1 WHERE eventId = :eventId")
    suspend fun markFireAlertPosted(eventId: String)

    @Query("DELETE FROM fire_alert_receipts WHERE receivedAt < :before")
    suspend fun deleteOldFireReceipts(before: Long)

    @Query("DELETE FROM notifications")
    suspend fun deleteAll()
}
