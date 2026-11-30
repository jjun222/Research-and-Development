package com.example.interfaceui.net

import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.NetworkInterface
import java.util.Collections

object BrokerDiscovery {
    private const val DISCOVERY_PORT = 30303
    private const val DISCOVERY_MESSAGE = "MQTT_DISCOVER"

    fun discover(
        timeoutMs: Int = 1500,
        callback: (BrokerInfo?) -> Unit
    ) {
        Thread {
            callback(discoverFirstBlocking(timeoutMs))
        }.start()
    }

    fun discoverAll(
        timeoutMs: Int = 1500,
        callback: (List<BrokerInfo>) -> Unit
    ) {
        Thread {
            callback(discoverAllBlocking(timeoutMs))
        }.start()
    }

    private fun discoverFirstBlocking(timeoutMs: Int): BrokerInfo? {
        return discoverAllBlocking(timeoutMs).firstOrNull()
    }

    private fun discoverAllBlocking(timeoutMs: Int): List<BrokerInfo> {
        val results = linkedMapOf<String, BrokerInfo>()

        val socket = DatagramSocket().apply {
            broadcast = true
            soTimeout = 250
            reuseAddress = true
        }

        try {
            val probe = DISCOVERY_MESSAGE.toByteArray(Charsets.UTF_8)
            val targets = linkedSetOf<InetAddress>()

            runCatching { targets.add(InetAddress.getByName("255.255.255.255")) }
            targets.addAll(getBroadcastAddresses())

            for (addr in targets) {
                runCatching {
                    val packet = DatagramPacket(probe, probe.size, addr, DISCOVERY_PORT)
                    socket.send(packet)
                }
            }

            val deadline = System.currentTimeMillis() + timeoutMs
            val buf = ByteArray(2048)

            while (System.currentTimeMillis() < deadline) {
                try {
                    val resp = DatagramPacket(buf, buf.size)
                    socket.receive(resp)

                    val body = String(resp.data, 0, resp.length, Charsets.UTF_8)
                    val responderIp = resp.address?.hostAddress ?: continue
                    val broker = parseResponse(body, responderIp) ?: continue
                    results[broker.serverUri] = broker
                } catch (_: Exception) {
                    // receive timeout, malformed packet 등은 무시하고 timeout까지 계속 수신
                }
            }
        } finally {
            socket.close()
        }

        return results.values.sortedBy { it.serverUri }
    }

    private fun parseResponse(body: String, responderIp: String): BrokerInfo? {
        try {
            val json = JSONObject(body)

            val ip = json.optString("ip")
                .ifBlank { json.optString("host") }
                .ifBlank { responderIp }

            val mqttUri = firstNonBlank(
                json.optString("mqtt_uri"),
                json.optString("serverUri")
            )

            val port = json.optInt("port", 1883)
            val name = firstNonBlank(json.optString("name"))

            val videoUrl = firstNonBlank(
                json.optString("video_url"),
                json.optString("mjpeg_url")
            )

            val snapshotUrl = firstNonBlank(json.optString("snapshot_url"))

            return BrokerInfo(
                ip = ip,
                port = port,
                name = name,
                responderIp = responderIp,
                mqttUri = mqttUri,
                videoUrl = videoUrl,
                snapshotUrl = snapshotUrl
            )
        } catch (_: Exception) {
            // JSON이 아니면 아래 legacy text format 처리
        }

        return try {
            val text = body.trim()
            if (!text.contains(":")) return null

            val parts = text.split(":")
            val ip = parts.getOrNull(0)?.trim().orEmpty()
            val port = parts.getOrNull(1)?.trim()?.toIntOrNull() ?: 1883

            if (ip.isNotBlank()) {
                BrokerInfo(ip = ip, port = port, responderIp = responderIp)
            } else {
                null
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun firstNonBlank(vararg values: String?): String? {
        return values.firstOrNull { !it.isNullOrBlank() }?.trim()
    }

    private fun getBroadcastAddresses(): Set<InetAddress> {
        val out = linkedSetOf<InetAddress>()

        val interfaces = try {
            Collections.list(NetworkInterface.getNetworkInterfaces())
        } catch (_: Exception) {
            emptyList()
        }

        interfaces.forEach { ni ->
            try {
                if (!ni.isUp || ni.isLoopback) return@forEach
                ni.interfaceAddresses.forEach { ia ->
                    ia.broadcast?.let { out.add(it) }
                }
            } catch (_: Exception) {
                // ignore
            }
        }

        return out
    }
}
