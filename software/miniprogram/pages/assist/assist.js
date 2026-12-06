const api = require("../../utils/api")
const a11y = require("../../utils/a11y")
const tts = require("../../utils/tts")
const asr = require("../../utils/asr")
const depth = require("../../utils/depth")
const config = require("../../utils/config")

function shortGoal(mainTask) {
  return String(mainTask || "")
    .replace(/请|帮我|一下/g, "")
    .replace(/找|买|拿/g, "")
    .replace(/[：:，,。；;]/g, "")
    .trim()
    .slice(0, 12)
}

function wrapTaskSpeech(decision, mainTask, speech) {
  const spoken = String(speech || "").trim()
  const goal = shortGoal(mainTask)
  if (!goal) {
    return spoken
  }
  if (/正在帮你找|帮你找/.test(spoken)) {
    return spoken
  }
  if (decision === "switch") {
    return `好，改成找${goal}。${spoken}`
  }
  if (decision === "refine") {
    return `继续帮你找${goal}。${spoken}`
  }
  return spoken
}

Page({
  data: {
    statusText: "正在准备摄像头",
    statusLabel: "当前状态：正在准备摄像头",
    liveOn: false,
    liveLabel: "开始实时辅助",
    liveAria: "开始实时辅助",
    recording: false,
    voiceLabel: "按住说话",
    voiceAria: "按住说话说出需求，松开后开始识别。",
    busy: false,
    cameraReady: false,
    cameraStatus: "正在准备摄像头",
    question: config.taskById("avoid_obstacle").question,
    result: null,
    resultSpeech: "还没有识别结果。",
    resultAnnouncement: "",
    resultStatus: "",
    riskClass: "",
    mainTaskText: "",
  },

  onLoad() {
    this._inference = null
    this._timer = null
    this._wantLive = false
    this._visible = false
    this._frameVersion = 0
    this._lastResult = null
    this._lastSpeakAt = 0
    this._safetyShown = false
    this._recording = false
    this._voicePromise = null
    this._voicePressAt = 0
    this._voiceStarting = false
    this._transcribing = false
    this._pendingConfirm = null
    this._voiceCancelBeforeStart = false
    this._resumeLive = false
    this._mainTaskText = ""
    this._sessionId = config.getSessionId()
    this._sensors = { camera: false, tof: false }
    this._tofMm = ""
    this.refreshSettings()
  },

  onShow() {
    this._visible = true
    this.refreshSettings()
    config.saveHighlights()
    if (this._wantLive && this.data.cameraReady && !this.data.liveOn) {
      this.startLive()
    }
  },

  onHide() {
    this._visible = false
    this._cancelRecording(true)
    this.stopLive()
    tts.stop()
  },

  onUnload() {
    this._visible = false
    this._cancelRecording(true)
    this.stopLive()
    tts.stop()
  },

  refreshSettings() {
    const app = getApp()
    this.settings = config.loadSettings()
    app.globalData.settings = this.settings
  },

  onCameraInit() {
    this.setData({
      cameraReady: true,
      cameraStatus: "摄像头就绪",
      statusText: "摄像头已就绪",
      statusLabel: "当前状态：摄像头已就绪",
    })
    if (!config.hasSeenSafety() && !this._safetyShown) {
      this.onShowSafety()
    } else if (this._visible && this._wantLive) {
      this.startLive()
    }
  },

  onCameraError() {
    this.stopLive()
    tts.stop()
    this.setData({
      cameraReady: false,
      cameraStatus: "摄像头不可用",
      statusText: "摄像头不可用",
      statusLabel: "当前状态：摄像头不可用",
    })
    this.askCameraPermission()
  },

  onCameraStop() {
    this.stopLive()
    tts.stop()
    this.setData({
      cameraReady: false,
      cameraStatus: "摄像头已停止",
      statusText: "摄像头已停止",
      statusLabel: "当前状态：摄像头已停止",
    })
  },

  onShowSafety() {
    this._safetyShown = true
    wx.showModal({
      title: "使用须知",
      content: config.SAFETY_TEXT,
      showCancel: false,
      confirmText: "我知道了",
      success: (res) => {
        if (res.confirm) config.markSafetySeen()
      },
      fail: () => { this._safetyShown = false },
    })
  },

  async askCameraPermission() {
    const go = await a11y.confirmOpenSetting()
    if (!go) {
      return
    }
    wx.openSetting({
      success: (res) => {
        if (res.authSetting && res.authSetting["scope.camera"]) {
          this.setData({
            cameraStatus: "正在准备摄像头",
            statusText: "正在准备摄像头",
            statusLabel: "当前状态：正在准备摄像头",
          })
        }
      },
    })
  },

  onToggleLive() {
    if (this._recording || this._voiceStarting || this._transcribing) {
      this._cancelRecording(true)
      this._frameVersion += 1
    }
    if (this.data.liveOn) {
      this._wantLive = false
      this.stopLive()
      tts.stop()
      return
    }
    this._wantLive = true
    this.startLive()
  },

  startLive(options) {
    if (this.data.liveOn) {
      return
    }
    if (!this.data.cameraReady) {
      a11y.showError("摄像头未就绪", "请允许摄像头权限后，再开始实时辅助。")
      return
    }
    const skipImmediate = Boolean(options && options.skipImmediate)
    const hunting = shortGoal(this._mainTaskText || this.data.mainTaskText)
    this._lastResult = null
    this.setData({
      liveOn: true,
      liveLabel: "停止实时辅助",
      liveAria: "停止实时辅助",
      statusText: hunting ? `正在帮你找${hunting}` : "实时辅助中",
      statusLabel: hunting ? `当前状态：正在帮你找${hunting}` : "当前状态：实时辅助中",
    })
    if (!skipImmediate) {
      this.captureAndInfer("live")
    }
    this._timer = setInterval(() => {
      this.captureAndInfer("live")
    }, 2500)
  },

  stopLive() {
    this._frameVersion += 1
    this._pendingConfirm = null
    if (this._timer) {
      clearInterval(this._timer)
      this._timer = null
    }
    this.setData({
      liveOn: false,
      liveLabel: "开始实时辅助",
      liveAria: "开始实时辅助",
      busy: false,
      statusText: "已停止",
      statusLabel: "当前状态：已停止",
      resultStatus: this.data.result ? "上次识别结果" : "",
    })
  },

  onPreciseConfirm() {
    return this._confirmWithFrame()
  },

  _confirmWithFrame(spokenText = "", question = this.data.question) {
    if (!this._visible || this._recording || this._voiceStarting || this._transcribing || this.data.busy) {
      return
    }
    if (this._inference) {
      this._pendingConfirm = { spokenText, question }
      this.setData({
        busy: true,
        statusText: "正在精确确认",
        statusLabel: "当前状态：正在精确确认",
        resultStatus: "正在精确确认",
      })
      return
    }
    return this.captureAndInfer("precise", spokenText, question)
  },

  async onVoicePress() {
    if (this._recording || this._voiceStarting || this._transcribing || this.data.busy) {
      return
    }
    this._voiceCancelBeforeStart = false
    this._voiceStarting = true
    this.refreshSettings()
    const allowed = await this._ensureRecordPermission()
    this._voiceStarting = false
    if (!allowed || this._voiceCancelBeforeStart || !this._visible) {
      return
    }
    this._resumeLive = this.data.liveOn
    if (this.data.liveOn) {
      this.stopLive()
    }
    tts.stop()
    this._recording = true
    this._voicePressAt = Date.now()
    this.setData({
      recording: true,
      voiceLabel: "松开结束",
      voiceAria: "正在录音，松开后识别你说的话。",
      statusText: "正在录音，请说话",
      statusLabel: "当前状态：正在录音，请说话",
      resultStatus: this.data.result ? "正在录音，请说话" : "",
    })
    wx.vibrateShort({ type: "medium" })
    try {
      this._voicePromise = asr.startPluginRecognition()
      this._voicePromise.catch(() => {})
    } catch (error) {
      this._recording = false
      this.setData({
        recording: false,
        voiceLabel: "按住说话",
        voiceAria: "按住说话说出需求，松开后开始识别。",
      })
      this._voiceFail(error.message || "无法开始录音")
    }
  },

  async onVoiceRelease() {
    if (!this._recording) {
      this._voiceCancelBeforeStart = true
      return
    }
    const held = Date.now() - (this._voicePressAt || 0)
    const version = this._frameVersion
    this._recording = false
    this._transcribing = true
    this.setData({
      recording: false,
      voiceLabel: "按住说话",
      voiceAria: "按住说话说出需求，松开后开始识别。",
      statusText: "正在把语音交给模型",
      statusLabel: "当前状态：正在把语音交给模型",
      resultStatus: this.data.result ? "正在识别语音" : "",
    })
    asr.stopPluginRecognition()
    if (held < 400) {
      this._voicePromise = null
      this._transcribing = false
      this._voiceFail("按得太短，请按住说话后再松开。")
      return
    }
    try {
      const voice = await (this._voicePromise || Promise.reject(new Error("录音未开始")))
      this._voicePromise = null
      if (this._inference) await this._inference
      if (!this._visible || version !== this._frameVersion) return
      const text = String((voice && voice.text) || "").trim()
      if (!text) {
        this._voiceFail("没听清，请长按再说一次。")
        return
      }
      this.setData({
        question: text,
        statusText: `听到：${text}`,
        statusLabel: `当前状态：听到 ${text}`,
      })
      await this.captureAndInfer("precise", text, text)
      if (this._visible && version === this._frameVersion) this._restoreAfterVoice()
    } catch (error) {
      this._voicePromise = null
      if (this._visible && version === this._frameVersion) {
        this._voiceFail(error.message || "没听清，请长按再说一次。")
      }
    } finally {
      this._transcribing = false
    }
  },

  onVoiceCancel() {
    this._cancelRecording(false)
  },

  _cancelRecording(silent) {
    this._voiceCancelBeforeStart = true
    if (silent) this._resumeLive = false
    if (!this._recording && !this._voicePromise) {
      return
    }
    this._recording = false
    this._voicePromise = null
    asr.stopPluginRecognition()
    this.setData({
      recording: false,
      voiceLabel: "按住说话",
      voiceAria: "按住说话说出需求，松开后开始识别。",
    })
    if (!silent) {
      this.setData({
        statusText: "已取消录音",
        statusLabel: "当前状态：已取消录音",
        resultStatus: this.data.result ? "上次识别结果" : "",
      })
      this._restoreAfterVoice()
    }
  },

  async _ensureRecordPermission() {
    try {
      const setting = await new Promise((resolve, reject) => {
        wx.getSetting({
          success: resolve,
          fail: reject,
        })
      })
      if (setting.authSetting && setting.authSetting["scope.record"]) {
        return true
      }
      if (setting.authSetting && setting.authSetting["scope.record"] === false) {
        const go = await this._confirmOpenRecordSetting()
        if (!go) {
          return false
        }
        const opened = await new Promise((resolve) => {
          wx.openSetting({
            success: (res) => resolve(Boolean(res.authSetting && res.authSetting["scope.record"])),
            fail: () => resolve(false),
          })
        })
        return opened
      }
      await new Promise((resolve, reject) => {
        wx.authorize({
          scope: "scope.record",
          success: resolve,
          fail: reject,
        })
      })
      return true
    } catch (error) {
      a11y.showError("需要麦克风权限", "请允许使用麦克风，才能用语音说出要找什么。")
      return false
    }
  },

  _confirmOpenRecordSetting() {
    return new Promise((resolve) => {
      wx.showModal({
        title: "需要麦克风权限",
        content: "请在设置中允许使用麦克风，才能语音说出需求。",
        confirmText: "去设置",
        cancelText: "取消",
        success(res) {
          resolve(Boolean(res.confirm))
        },
        fail() {
          resolve(false)
        },
      })
    })
  },

  _voiceFail(message) {
    const speech = message || "没听清，请长按再说一次。"
    this.setData({
      statusText: speech,
      statusLabel: `当前状态：${speech}`,
      resultStatus: this.data.result ? speech : "",
    })
    tts.speak(this.settings, speech)
    this._restoreAfterVoice()
  },

  _restoreAfterVoice() {
    const resume = this._resumeLive
    this._resumeLive = false
    if (resume && this.data.cameraReady && !this.data.liveOn) {
      this._wantLive = true
      this.startLive({ skipImmediate: true })
      return
    }
  },

  onChooseTask() {
    if (this.data.busy || this._recording || this._voiceStarting || this._transcribing) return
    wx.showActionSheet({
      itemList: config.TASKS.map((task) => task.label),
      success: ({ tapIndex }) => {
        const task = config.TASKS[tapIndex]
        if (task) this._confirmWithFrame(task.label, task.question)
      },
    })
  },

  onReplay() {
    const speech = this.data.resultSpeech
    if (!this.data.result) {
      a11y.showError("没有可播报内容", "请先完成一次识别。")
      return
    }
    tts.speak(this.settings, speech)
  },

  onStopSpeech() {
    tts.stop()
  },

  onOpenSettings() {
    wx.navigateTo({ url: "/pages/settings/settings" })
  },

  takePhoto(quality) {
    return new Promise((resolve, reject) => {
      const camera = wx.createCameraContext()
      camera.takePhoto({
        quality,
        success: (res) => resolve(res.tempImagePath),
        fail: (error) => reject(new Error(error.errMsg || "拍照失败")),
      })
    })
  },

  async captureAndInfer(mode, spokenText = "", question = this.data.question) {
    if (!this._visible || this._inference || (mode === "live" && (this.data.busy || !this.data.liveOn))) {
      return
    }
    if (!this.data.cameraReady) {
      if (mode === "precise") {
        a11y.showError("摄像头未就绪", "请允许摄像头权限后再识别。")
      }
      return
    }
    this.refreshSettings()
    if (!this.settings.apiBaseUrl) {
      if (mode === "precise") {
        a11y.showError("未配置服务器", "请先到设置页填写 API 地址。")
      }
      return
    }

    const version = this._frameVersion
    const inference = this._captureAndInfer(mode, spokenText, question, version)
    this._inference = inference
    try {
      await inference
    } finally {
      this._inference = null
      const next = this._pendingConfirm
      this._pendingConfirm = null
      if (next && this._visible) {
        this.setData({ busy: false })
        this._confirmWithFrame(next.spokenText, next.question)
      }
    }
  },

  async _captureAndInfer(mode, spokenText, question, version) {
    const isPrecise = mode === "precise"
    const isCurrent = () => this._visible && version === this._frameVersion
    this.setData({
      busy: isPrecise,
      statusText: isPrecise ? "正在精确确认" : this.data.liveOn ? "实时辅助中，正在识别" : "正在识别",
      statusLabel: isPrecise ? "当前状态：正在精确确认" : "当前状态：正在识别",
      resultStatus: isPrecise && this.data.result ? "正在精确确认" : this.data.resultStatus,
    })

    let failed = false
    try {
      const capturedAt = Date.now()
      const filePath = await this.takePhoto(isPrecise ? "high" : "normal")
      const distanceBand = await depth.estimateDistanceBand(filePath, {
        enabled: this.settings.enableDepth,
      })
      if (!isCurrent()) return
      const payload = await api.infer(this.settings, filePath, {
        question,
        mode,
        modelProfile: this.settings.modelProfile,
        distanceBand,
        sessionId: this._sessionId || config.getSessionId(),
        userId: config.getUserId(),
        spokenText,
        frameAgeMs: Date.now() - capturedAt,
        tofMm: this._sensors && this._sensors.tof ? this._tofMm || "" : "",
      })
      if (isCurrent()) this.handleInferPayload(payload, mode)
    } catch (error) {
      if (!isCurrent() || (error && error.code === 429 && !isPrecise)) return
      failed = true
      if (isPrecise) {
        a11y.showError("识别失败", error.message || "请检查服务器地址、口令和网络。")
      }
      this.setData({
        statusText: this.data.liveOn ? "实时辅助中，上次识别失败" : "识别失败",
        statusLabel: this.data.liveOn ? "当前状态：实时辅助中，上次识别失败" : "当前状态：识别失败",
        resultStatus: this.data.result ? "识别失败，显示上次结果" : "",
      })
    } finally {
      if (isCurrent() && isPrecise) this.setData({ busy: false })
      if (isCurrent() && !failed && !this._pendingConfirm) {
        const hunting = shortGoal(this._mainTaskText || this.data.mainTaskText)
        const status = hunting ? `正在帮你找${hunting}` : this.data.liveOn ? "实时辅助中" : "已停止"
        this.setData({
          statusText: status,
          statusLabel: `当前状态：${status}`,
        })
      }
    }
  },

  handleInferPayload(payload, mode) {
    if (payload && (payload.expired || payload.state_current === false)) return
    if (!payload || payload.status === "error" || !payload.result) {
      throw new Error((payload && payload.error) || "没有可用的识别结果，请再试一次。")
    }
    const result = payload.result
    const now = Date.now()
    const highRisk = result.risk_level === "high"
    const announcement = a11y.buildResultAnnouncement(result)
    const speech = highRisk && !announcement.startsWith("注意") ? `注意，${announcement}` : announcement
    if (payload.sensors && typeof payload.sensors.camera === "boolean") {
      this._sensors = payload.sensors
    }
    config.saveHighlights()
    const task = payload.task || {}
    const mainTask = task.main_task !== undefined ? task.main_task : result.main_task || this.data.mainTaskText || ""
    const speakNow = payload.speak !== false && (
      mode === "precise" ||
      a11y.shouldSpeak(this._lastResult, result, this._lastSpeakAt, now))

    this._lastResult = result
    const patch = {
      result,
      resultSpeech: speech,
      riskClass: highRisk ? "risk-high" : "",
      resultStatus: "",
      mainTaskText: mainTask,
    }
    if (task.intent) {
      patch.question = task.question || this.data.question
    }
    this._mainTaskText = mainTask
    const hunting = shortGoal(mainTask)
    if (hunting) {
      patch.statusText = `正在帮你找${hunting}`
      patch.statusLabel = `当前状态：正在帮你找${hunting}`
    }
    const spoken = highRisk ? speech : wrapTaskSpeech(task.decision, mainTask, speech)
    if (speakNow) {
      this._lastSpeakAt = now
      patch.resultAnnouncement = spoken
      patch.resultSpeech = spoken
    }
    this.setData(patch)

    a11y.vibrateForRisk(result.risk_level)
    if (speakNow) {
      tts.speak(this.settings, spoken)
    }
  },
})
