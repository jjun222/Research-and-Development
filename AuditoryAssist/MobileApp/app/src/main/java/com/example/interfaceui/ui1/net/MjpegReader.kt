package com.example.interfaceui.net

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.ByteArrayOutputStream
import java.io.EOFException
import java.io.IOException

class MjpegReader(url: String) {
    private val call = client.newCall(
        Request.Builder().url(url).header("User-Agent", "Android-MJPEG").build()
    )

    fun cancel() = call.cancel()

    // 호출자가 IO 스레드에서 실행한다. cancel()은 대기 중인 HTTP 읽기도 중단한다.
    suspend fun read(onFrame: suspend (Bitmap) -> Unit) {
        call.execute().use { response ->
            if (!response.isSuccessful) throw IOException("HTTP ${response.code}")
            val body = response.body ?: throw IOException("Empty response")
            val input = body.byteStream()
            val buffer = ByteArray(8192)
            val jpeg = ByteArrayOutputStream()
            var collecting = false
            var previous = -1
            while (!call.isCanceled()) {
                val count = input.read(buffer)
                if (count < 0) throw EOFException("MJPEG stream ended")
                for (i in 0 until count) {
                    val byte = buffer[i].toInt() and 0xff
                    if (collecting) {
                        jpeg.write(byte)
                        if (jpeg.size() > MAX_FRAME_BYTES) throw IOException("Frame too large")
                        if (previous == 0xff && byte == 0xd9) {
                            collecting = false
                            val bytes = jpeg.toByteArray()
                            BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.let { onFrame(it) }
                        }
                    } else if (previous == 0xff && byte == 0xd8) {
                        jpeg.reset()
                        jpeg.write(0xff)
                        jpeg.write(0xd8)
                        collecting = true
                    }
                    previous = byte
                }
            }
        }
    }

    private companion object {
        val client = OkHttpClient()
        const val MAX_FRAME_BYTES = 16 * 1024 * 1024
    }
}
