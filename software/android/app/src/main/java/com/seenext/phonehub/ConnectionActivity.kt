package com.seenext.phonehub

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.widget.Button
import android.widget.EditText

class ConnectionActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        title = "连接设置"
        setContentView(R.layout.activity_connection)
        val cloud = findViewById<EditText>(R.id.cloud)
        val token = findViewById<EditText>(R.id.token)
        val key = findViewById<EditText>(R.id.gateway)
        val prefs = getSharedPreferences(HubService.PREFS, MODE_PRIVATE)
        cloud.setText(prefs.getString(HubService.EXTRA_GATEWAY, ""))
        token.setText(prefs.getString(HubService.EXTRA_TOKEN, ""))
        key.setText(prefs.getString(HubService.EXTRA_API_KEY, ""))
        findViewById<Button>(R.id.save).setOnClickListener {
            val address = cloud.text.toString().trim().trimEnd('/')
            val uri = Uri.parse(address)
            if (address.isNotEmpty() && (uri.scheme !in setOf("http", "https") || uri.host.isNullOrEmpty() || uri.userInfo != null || uri.query != null || uri.fragment != null)) {
                cloud.error = "请输入完整的 HTTP 或 HTTPS 服务地址。"
                cloud.requestFocus()
                return@setOnClickListener
            }
            prefs.edit()
                .putString(HubService.EXTRA_GATEWAY, address)
                .putString(HubService.EXTRA_TOKEN, token.text.toString().trim())
                .putString(HubService.EXTRA_API_KEY, key.text.toString().trim())
                .apply()
            startForegroundService(Intent(this, HubService::class.java))
            finish()
        }
        findViewById<Button>(R.id.cancel).setOnClickListener { finish() }
    }
}
