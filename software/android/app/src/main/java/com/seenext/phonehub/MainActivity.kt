package com.seenext.phonehub

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.view.ViewGroup
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import java.io.ByteArrayInputStream
import java.util.Locale

class MainActivity : Activity() {
    private lateinit var home: WebView
    private val origin = Uri.parse(PhoneAddress.glassesPage())
    private var pendingMic: PermissionRequest? = null
    private var askingForMic = false
    private var resetOnResume = false
    private var visible = false
    private var tts: TextToSpeech? = null
    private var speechInitialized = false
    private var speechReady = false
    private var waitingSpeech: String? = null
    private var waitingGuide: String? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        window.statusBarColor = Color.rgb(23, 14, 38)
        window.navigationBarColor = window.statusBarColor
        home = findViewById(R.id.home)
        home.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            builtInZoomControls = true
            displayZoomControls = false
        }
        home.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean = true

            // Only APK assets may supply page content. Loopback is used for data requests.
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                if (!isHomeOrigin(request.url)) return blocked()
                val path = request.url.path
                if (request.method == "GET") {
                    val asset = when (path) {
                        "/" -> "index.html" to "text/html"
                        "/speaker.css" -> "speaker.css" to "text/css"
                        "/speaker.js" -> "speaker.js" to "application/javascript"
                        else -> null
                    }
                    if (asset != null && (path != "/" || request.isForMainFrame)) {
                        return WebResourceResponse(asset.second, "UTF-8", assets.open("speaker/${asset.first}")).apply {
                            responseHeaders = mapOf("Content-Security-Policy" to
                                "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src blob: data:; frame-src 'none'; form-action 'none'")
                        }
                    }
                    if (path == "/preview" && !request.isForMainFrame) return null
                    if (path == "/voice-guide.js" && !request.isForMainFrame) {
                        return WebResourceResponse("application/javascript", "UTF-8", assets.open("voice-guide.js"))
                    }
                }
                if (!request.isForMainFrame && request.method == "POST" && path in setOf("/live", "/transcribe", "/precise")) return null
                return blocked()
            }
        }
        home.webChromeClient = object : WebChromeClient() {
            override fun onPermissionRequest(request: PermissionRequest) {
                if (!visible || !isHomeOrigin(request.origin) || PermissionRequest.RESOURCE_AUDIO_CAPTURE !in request.resources) {
                    request.deny()
                    return
                }
                if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                    request.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
                    return
                }
                pendingMic?.deny()
                pendingMic = request
                if (!askingForMic) {
                    askingForMic = true
                    requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), MICROPHONE)
                }
            }

            override fun onPermissionRequestCanceled(request: PermissionRequest) {
                if (pendingMic === request) pendingMic = null
            }
        }
        home.addJavascriptInterface(AppControls(), "PhoneApp")
        tts = TextToSpeech(this) { code ->
            speechInitialized = true
            if (!isDestroyed && code == TextToSpeech.SUCCESS) {
                speechReady = tts?.setLanguage(Locale.SIMPLIFIED_CHINESE)?.let { it >= 0 } == true
                tts?.setSpeechRate(0.92f)
                tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                    override fun onStart(id: String?) {}
                    override fun onDone(id: String?) = guideDone(id)
                    @Deprecated("Required by Android") override fun onError(id: String?) = guideDone(id)
                })
            }
            val pendingText = waitingSpeech
            val pendingId = waitingGuide
            waitingSpeech = null
            waitingGuide = null
            if (visible && speechReady && pendingText != null) {
                if (tts?.speak(pendingText, TextToSpeech.QUEUE_FLUSH, null, pendingId ?: "result") != TextToSpeech.SUCCESS) {
                    guideDone(pendingId)
                }
            } else {
                guideDone(pendingId)
            }
        }
        home.loadUrl(origin.toString())
    }

    private fun isHomeOrigin(uri: Uri) = uri.scheme == origin.scheme && uri.encodedAuthority == origin.encodedAuthority

    private fun blocked() = WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden", emptyMap(), ByteArrayInputStream(ByteArray(0)))

    private inner class AppControls {
        @JavascriptInterface fun speakGuide(text: String, number: String) = runOnUiThread {
            if (visible && !isDestroyed && number.toLongOrNull() != null) {
                val id = "guide-$number"
                if (speechReady) {
                    if (tts?.speak(text.take(400), TextToSpeech.QUEUE_FLUSH, null, id) == TextToSpeech.ERROR) guideDone(id)
                } else if (speechInitialized) {
                    guideDone(id)
                } else {
                    waitingSpeech = text.take(400)
                    waitingGuide = id
                }
            }
        }
        @JavascriptInterface fun openConnection() = runOnUiThread {
            if (visible && !isFinishing) startActivity(Intent(this@MainActivity, ConnectionActivity::class.java))
        }
        @JavascriptInterface fun speak(text: String) = runOnUiThread {
            if (visible && !isDestroyed) {
                val line = text.take(400)
                waitingGuide = null
                if (speechReady) tts?.speak(line, TextToSpeech.QUEUE_FLUSH, null, "result")
                else waitingSpeech = line
            }
        }
        @JavascriptInterface fun stopSpeech() = runOnUiThread { silence() }
    }

    private fun silence() {
        waitingSpeech = null
        waitingGuide = null
        tts?.stop()
    }

    private fun guideDone(id: String?) {
        if (id?.startsWith("guide-") != true) return
        val number = id.removePrefix("guide-").toLongOrNull() ?: return
        runOnUiThread {
            if (!isDestroyed) home.evaluateJavascript(
                "window.dispatchEvent(new CustomEvent('seenext:guide-end',{detail:'$number'}))", null,
            )
        }
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(code, permissions, results)
        if (code != MICROPHONE) return
        askingForMic = false
        val request = pendingMic ?: return
        pendingMic = null
        if (visible && results.firstOrNull() == PackageManager.PERMISSION_GRANTED) {
            request.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
        } else request.deny()
    }

    override fun onStart() {
        super.onStart()
        visible = true
        startForegroundService(Intent(this, HubService::class.java))
        home.onResume()
    }

    override fun onStop() {
        visible = false
        pendingMic?.deny()
        pendingMic = null
        silence()
        home.evaluateJavascript("window.dispatchEvent(new Event('phone-background'))", null)
        home.onPause()
        super.onStop()
    }

    override fun onPause() {
        super.onPause()
        // A fast task switch can pause and resume without ever stopping this activity.
        // Keep the microphone permission sheet attached to its pending web request.
        if (!askingForMic) {
            resetOnResume = true
            silence()
            home.evaluateJavascript("window.dispatchEvent(new Event('phone-background'))", null)
        }
    }

    override fun onResume() {
        super.onResume()
        if (resetOnResume) {
            resetOnResume = false
            home.evaluateJavascript("window.dispatchEvent(new Event('phone-background'))", null)
        }
    }

    @Deprecated("Handles the in-page dialog on supported Android versions")
    override fun onBackPressed() {
        home.evaluateJavascript("(() => { const d = document.querySelector('#voice-guide[open]') || document.querySelector('dialog[open]'); if (d) d.close(); return !!d; })()") {
            if (it != "true" && !isFinishing) finish()
        }
    }

    override fun onDestroy() {
        home.removeJavascriptInterface("PhoneApp")
        (home.parent as? ViewGroup)?.removeView(home)
        home.destroy()
        tts?.shutdown()
        tts = null
        super.onDestroy()
    }

    companion object { private const val MICROPHONE = 12 }
}
