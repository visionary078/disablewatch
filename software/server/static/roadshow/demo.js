
(() => {
  const byId = id => document.getElementById(id);
  const phone = byId("viewfinder");
  const modeLabel = byId("mode-label");
  const hint = byId("phone-hint");
  const announcement = byId("announcement");
  const history = byId("command-history");
  const emptyHistory = byId("empty-history");
  const settings = byId("settings");
  const opener = byId("open-settings");
  const scene = byId("scene");
  const vision = byId("toggle-vision");
  const voice = byId("simulate-voice");
  const confirm = byId("confirm-view");
  const audioButton = byId("speech-toggle");
  const audioStatus = byId("speech-note");

  const examples = {
    produce: {
      transcript: "帮我找香蕉",
      command: "寻找香蕉",
      result: "模拟提示：香蕉在你正前方，挂在货架上方。"
    },
    price: {
      transcript: "读一下这个价签",
      command: "识别价签",
      result: "模拟提示：价签显示三元五角。"
    },
    checkout: {
      transcript: "帮我找收银台",
      command: "寻找收银台",
      result: "模拟提示：收银台在你右前方。留意周围障碍。"
    }
  };
  const modes = {
    off: ["识别已关闭", "在画面上滑，开始视觉识别"],
    live: ["视觉识别中", "再上滑精确确认，或左滑按住说话"],
    voice: ["语音识别中", "正在听，松手提交"],
    precise: ["精确确认中", "等待确认，完成后自动返回"]
  };
  const sound = window.speechSynthesis;
  let speechEnabled = false;
  let utterance;
  let mode = "off";
  let pointer;
  let confirmation;
  let requested;
  const commands = [];

  function speak(text) {
    if (!speechEnabled || document.hidden) return;
    sound.cancel();
    const line = new SpeechSynthesisUtterance(text);
    utterance = line;
    line.lang = "zh-CN";
    line.rate = 0.92;
    const chinese = sound.getVoices().find(voice => /^zh/i.test(voice.lang));
    if (chinese) line.voice = chinese;
    line.onerror = event => {
      if (utterance === line && speechEnabled && event.error !== "interrupted" && event.error !== "canceled") {
        audioStatus.textContent = "设备暂时无法朗读。仍可查看状态或使用系统读屏。";
      }
    };
    sound.speak(line);
  }

  function setMode(next, text, spoken) {
    mode = next;
    const [label, help] = modes[next];
    phone.dataset.mode = next;
    modeLabel.textContent = label;
    hint.textContent = text || help;
    announcement.textContent = spoken || (text ? label + "。" + text : label + "。" + help);
    vision.textContent = next === "off" ? "开启视觉识别" : "关闭视觉识别";
    voice.disabled = confirm.disabled = next !== "live";
    speak(spoken || label + "。");
  }

  function stop() {
    if (mode === "off") return;
    clearTimeout(confirmation);
    requested = undefined;
    setMode("off");
  }

  function startVoice() {
    if (mode === "live") setMode("voice");
  }

  function finishVoice() {
    if (mode !== "voice") return;
    requested = examples[scene.value];
    commands.unshift(requested.command);
    commands.length = Math.min(commands.length, 3);
    history.replaceChildren(...commands.map((command, index) => {
      const row = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = command;
      row.append(name);
      if (index === 0) {
        const latest = document.createElement("small");
        latest.textContent = "最新";
        row.append(latest);
      }
      return row;
    }));
    history.hidden = false;
    emptyHistory.hidden = true;
    setMode("live", "听到「" + requested.transcript + "」", "听到：" + requested.transcript + "。已返回视觉识别。");
  }

  function startConfirmation() {
    if (mode !== "live") return;
    setMode("precise");
    confirmation = setTimeout(() => {
      const result = requested?.result || "模拟提示：还未指定目标，可以先左滑说出指令。";
      setMode("live", result, result + "已返回视觉识别。");
    }, 850);
  }

  function up() {
    if (mode === "off") setMode("live");
    else startConfirmation();
  }

  function dragDirection(event, start) {
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    const threshold = Math.max(24, Math.round(phone.clientWidth * 0.08));
    if (dx < -threshold && -dx > Math.abs(dy) * 1.25) return "left";
    if (Math.abs(dy) > threshold && Math.abs(dy) > Math.abs(dx) * 1.25) return dy < 0 ? "up" : "down";
    return "";
  }

  function cancelPointer(event) {
    if (!pointer || pointer.id !== event.pointerId) return;
    pointer = undefined;
    if (mode === "voice") setMode("live", "语音已取消", "已取消语音输入。");
  }

  phone.addEventListener("pointerdown", event => {
    if (pointer) {
      if (pointer.id !== event.pointerId && event.pointerType === "touch") {
        cancelPointer({ pointerId: pointer.id });
      }
      return;
    }
    if (!event.isPrimary || event.button !== 0 || event.target.closest("button")) return;
    pointer = { id: event.pointerId, x: event.clientX, y: event.clientY, direction: "" };
    phone.focus({ preventScroll: true });
    phone.setPointerCapture(event.pointerId);
  });
  phone.addEventListener("pointermove", event => {
    if (pointer?.id !== event.pointerId || pointer.direction) return;
    pointer.direction = dragDirection(event, pointer);
    if (pointer.direction === "left") startVoice();
  });
  phone.addEventListener("pointerup", event => {
    if (pointer?.id !== event.pointerId) return;
    const direction = pointer.direction || dragDirection(event, pointer);
    pointer = undefined;
    if (direction === "up") up();
    if (direction === "down") stop();
    if (direction === "left") {
      startVoice();
      finishVoice();
    }
  });
  phone.addEventListener("pointercancel", cancelPointer);
  phone.addEventListener("lostpointercapture", cancelPointer);
  phone.addEventListener("contextmenu", event => {
    if (pointer) event.preventDefault();
  });

  phone.addEventListener("keydown", event => {
    if (event.target !== phone || !["ArrowUp", "ArrowDown", " "].includes(event.key)) return;
    event.preventDefault();
    if (event.repeat || pointer) return;
    if (event.key === "ArrowUp") up();
    if (event.key === "ArrowDown") stop();
    if (event.key === " ") startVoice();
  });
  phone.addEventListener("keyup", event => {
    if (event.target !== phone || event.key !== " " || pointer) return;
    event.preventDefault();
    finishVoice();
  });
  phone.addEventListener("blur", () => {
    if (mode === "voice" && !pointer) setMode("live", "语音已取消", "已取消语音输入。");
  });

  opener.addEventListener("click", () => settings.showModal());
  settings.addEventListener("close", () => opener.focus());
  vision.addEventListener("click", () => {
    if (mode === "off") up();
    else stop();
    settings.close();
  });
  voice.addEventListener("click", () => {
    startVoice();
    finishVoice();
    settings.close();
  });
  confirm.addEventListener("click", () => {
    startConfirmation();
    settings.close();
  });

  audioButton.addEventListener("click", () => {
    if (!sound || typeof SpeechSynthesisUtterance === "undefined") {
      audioStatus.textContent = "此浏览器不支持朗读。仍可查看状态或使用系统读屏。";
      return;
    }
    speechEnabled = !speechEnabled;
    audioButton.setAttribute("aria-pressed", String(speechEnabled));
    audioButton.textContent = speechEnabled ? "关闭演示播报" : "开启演示播报";
    audioStatus.textContent = speechEnabled ? "演示播报已开启。" : "演示播报已关闭。";
    if (speechEnabled) speak(audioStatus.textContent + modeLabel.textContent + "。");
    else {
      utterance = undefined;
      sound.cancel();
    }
  });
  window.addEventListener("pagehide", () => {
    if (speechEnabled) sound.cancel();
  });
})();
