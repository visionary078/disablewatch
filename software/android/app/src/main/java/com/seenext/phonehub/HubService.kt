package com.seenext.phonehub

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder

class HubService : Service() {
    private var hub: HubServer? = null
    private var openedGateway = ""
    @Volatile private var destroyed = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        destroyed = false
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        val apiKey = prefs.getString(EXTRA_API_KEY, "").orEmpty().ifEmpty { BuildConfig.XIAOMI_API_KEY }
        val cloud = prefs.getString(EXTRA_GATEWAY, "").orEmpty()
        val token = prefs.getString(EXTRA_TOKEN, "").orEmpty()
        val signature = "$apiKey|$cloud|$token"
        try {
            postNotification("正在等眼镜把画面送来", foreground = true)
            if (hub == null || openedGateway != signature) {
                hub?.stop()
                hub = null
                lateinit var created: HubServer
                created = HubServer(assets, apiKey, { text ->
                    if (!destroyed && hub === created) postNotification(text, foreground = false)
                }, cloud, token)
                hub = created
                created.start()
                openedGateway = signature
            }
        } catch (error: Exception) {
            postNotification("没听上 8788：${error.message ?: error.javaClass.simpleName}", foreground = true)
        }
        return START_STICKY
    }

    override fun onDestroy() {
        destroyed = true
        hub?.stop()
        hub = null
        super.onDestroy()
    }

    private fun postNotification(text: String, foreground: Boolean) {
        if (destroyed) return
        val manager = getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26) {
            val channel = NotificationChannel(CHANNEL, "接收摄像头", NotificationManager.IMPORTANCE_LOW)
            manager.createNotificationChannel(channel)
        }
        val notification = Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setContentTitle("看见下一步")
            .setContentText(text)
            .setOngoing(true)
            .build()
        if (!foreground) {
            manager.notify(NOTIFICATION_ID, notification)
            return
        }
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    companion object {
        const val PREFS = "phone-hub"
        const val EXTRA_GATEWAY = "gateway"
        const val EXTRA_TOKEN = "token"
        const val EXTRA_API_KEY = "xiaomi_key"
        private const val CHANNEL = "phone-hub"
        private const val NOTIFICATION_ID = 7
    }
}
