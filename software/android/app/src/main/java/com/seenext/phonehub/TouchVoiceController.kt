package com.seenext.phonehub

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer

/** Uses the phone's installed speech service; no microphone exists on the touch module. */
class TouchVoiceController(private val activity: Activity, private val show: (String) -> Unit) : RecognitionListener {
    private var recognizer: SpeechRecognizer? = null
    private var listening = false
    private var armed = false
    private var working = true
    private val handler = Handler(Looper.getMainLooper())
    private val timeout = Runnable {
        recognizer?.cancel()
        listening = false
        report("语音超时，请重新轻触")
    }

    fun arm() {
        if (!SpeechRecognizer.isRecognitionAvailable(activity)) {
            report("手机未安装可用的语音识别服务；触摸仍可在调试页测试")
            return
        }
        if (recognizer == null) recognizer = SpeechRecognizer.createSpeechRecognizer(activity).also { it.setRecognitionListener(this) }
        armed = true
        report("镜腿语音已启用，长按说话、松开结束；短按待机或恢复。请保持应用前台")
    }

    fun press() {
        if (!armed || !working) return
        if (listening) {
            recognizer?.stopListening()
            report("正在识别这句话")
            return
        }
        if (HubVoiceBridge.onSpoken == null) {
            report("请先点击开始接收")
            return
        }
        listening = true
        report("正在打开手机麦克风")
        try {
            recognizer?.startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, "zh-CN")
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)
            })
            handler.postDelayed(timeout, 20000)
        } catch (_: Exception) { finish("启动语音失败，请检查麦克风权限和语音服务") }
    }

    fun startHold() { if (!listening) press() }
    fun endHold() {
        if (listening) { recognizer?.stopListening(); report("正在识别这句话") }
    }
    fun showPrecise(message: String) { if (working) report(message) }
    fun setWorking(value: Boolean) {
        if (working == value) return
        working = value
        if (!value) {
            listening = false
            handler.removeCallbacks(timeout)
            recognizer?.cancel()
            report("已待机；短按镜腿恢复")
        } else report(if (armed) "已恢复；长按镜腿说话，松开结束" else "已恢复；请先启用手机麦克风")
    }

    fun close() {
        armed = false
        listening = false
        handler.removeCallbacks(timeout)
        recognizer?.destroy()
        recognizer = null
        report("手机应用已离开前台，镜腿语音暂停")
    }

    private fun report(message: String) { HubVoiceBridge.status = message; show(message) }
    private fun finish(message: String) { handler.removeCallbacks(timeout); listening = false; report(message) }
    override fun onReadyForSpeech(params: Bundle?) { if (armed && working && listening) report("正在听，请对手机说话；松开镜腿结束") }
    override fun onBeginningOfSpeech() {}
    override fun onRmsChanged(rmsdB: Float) {}
    override fun onBufferReceived(buffer: ByteArray?) {}
    override fun onEndOfSpeech() { report("正在识别这句话") }
    override fun onError(error: Int) { if (armed && working) finish("语音未完成（错误 $error），请重试或用调试页输入文字") }
    override fun onResults(results: Bundle?) {
        if (!armed || !working || !listening) return
        val spoken = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty().trim()
        if (spoken.isEmpty()) { finish("没听清，请重新轻触"); return }
        finish("已听到：$spoken")
        HubVoiceBridge.onSpoken?.invoke(spoken)
    }
    override fun onPartialResults(partialResults: Bundle?) {}
    override fun onEvent(eventType: Int, params: Bundle?) {}
}
