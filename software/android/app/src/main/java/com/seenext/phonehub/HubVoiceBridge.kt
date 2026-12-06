package com.seenext.phonehub

/** Only the visible, explicitly armed Activity may open the phone microphone. */
object HubVoiceBridge {
    @Volatile var onPress: (() -> Unit)? = null
    @Volatile var onControl: ((String) -> Unit)? = null
    @Volatile var onSpoken: ((String) -> Unit)? = null
    @Volatile var status = "未启用手机麦克风"
}
