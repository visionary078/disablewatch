// Shared by the HTTPS page, the phone hub, and the embedded Android WebView.
(() => {
  const words = {
    idle: "识别关闭。",
    vision: "进入实时视觉识别。",
    voice: "进入语音识别。",
    precise: "进入精确确认。",
    afterVoice: "已返回视觉识别。",
    afterPrecise: "已返回实时视觉识别。",
    silence: "未听到语音输入，请重新说话。",
    noPicture: "没有画面。我不能说东西在哪。",
    noCamera: "没有摄像头。我看不到眼前。",
    needCamera: "请允许使用摄像头。允许之后我才能看。",
    timeout: "语音输入超时，已自动返回视觉识别。",
    busy: "系统处理繁忙，请稍后再试。",
    dark: "当前光线过暗，视觉识别受限，请移至明亮处。",
    bright: "当前光线过强，请避免强光直射镜头。",
    welcome: "欢迎使用本软件。当前为识别关闭状态。上滑屏幕，进入实时视觉识别。左滑不松手，进入语音识别；松手后，自动返回视觉识别。在实时视觉识别状态下，上滑一下，进入精确确认。请保持镜头平稳，对准目标，等待系统播报详细结果。精确确认结束后，会自动返回实时视觉识别。在实时视觉识别状态下，下滑屏幕，关闭识别。请开始操作。",
  };

  // Check for digital silence only. Quiet speech is still sent to the recognizer.
  function hasSignal(samples) {
    return samples.some(sample => Math.abs(sample) > 1 / 32768);
  }

  function lightingMonitor() {
    let canvas, previous = "", count = 0;
    return (image) => {
      if (!image) { previous = ""; count = 0; return ""; }
      if (!canvas) {
        canvas = document.createElement("canvas");
        canvas.width = canvas.height = 12;
      }
      const ctx = canvas.getContext("2d", {willReadFrequently: true});
      if (!ctx?.getImageData) return "";
      try {
        ctx.drawImage(image, 0, 0, 12, 12);
        const pixels = ctx.getImageData(0, 0, 12, 12).data;
        let dark = 0, bright = 0;
        for (let i = 0; i < pixels.length; i += 4) {
          const luma = .2126 * pixels[i] + .7152 * pixels[i+1] + .0722 * pixels[i+2];
          if (luma < 12) dark++;
          if (luma > 249) bright++;
        }
        const threshold = pixels.length / 4 * .95;
        const next = dark > threshold ? words.dark : bright > threshold ? words.bright : "";
        count = next && next === previous ? count + 1 : 1;
        previous = next;
        return next && count === 3 ? next : "";
      } catch { return ""; }
    };
  }

  function create(enabled = () => true) {
    let current;
    let counter = 0;
    function cancel() {
      if (!current) return;
      current.finish(false);
      if (window.PhoneApp) window.PhoneApp.stopSpeech();
      else window.speechSynthesis?.cancel();
    }
    function say(text) {
      cancel();
      if (!enabled() || document.hidden) return Promise.resolve(false);
      const native = window.PhoneApp;
      if (!native?.speakGuide && (!window.speechSynthesis || typeof SpeechSynthesisUtterance === "undefined")) {
        return Promise.resolve(false);
      }
      const id = String(++counter);
      return new Promise((resolve) => {
        const finish = (played) => {
          if (current?.id !== id) return;
          clearTimeout(current.timer);
          current = null;
          resolve(played);
        };
        // Some engines never signal completion after autoplay denial or audio focus loss.
        const timeoutMs = text === words.welcome ? 48000 : Math.max(4000, text.length * 420);
        current = { id, finish, timer: setTimeout(cancel, timeoutMs) };
        try {
          if (native?.speakGuide) native.speakGuide(text, id);
          else {
            const utterance = new SpeechSynthesisUtterance(text);
            utterance.lang = "zh-CN";
            utterance.rate = 0.95;
            utterance.onend = () => finish(true);
            utterance.onerror = () => finish(false);
            window.speechSynthesis.cancel();
            window.speechSynthesis.speak(utterance);
          }
        } catch {
          finish(false);
        }
      });
    }
    window.addEventListener("seenext:guide-end", (event) => {
      if (current && event.detail === current.id) current.finish(true);
    });
    function init(pageKey, isIdle) {
      const dialog = document.getElementById("voice-guide");
      const replay = document.getElementById("replay-guide");
      function open() {
        if (!dialog.open) dialog.showModal();
        say(words.welcome);
      }
      document.getElementById("guide-words").textContent = words.welcome;
      document.getElementById("read-guide").addEventListener("click", () => say(words.welcome));
      replay.addEventListener("click", open);
      dialog.addEventListener("close", () => {
        cancel();
        try { localStorage.setItem(pageKey, "1"); } catch { /* This visit still works. */ }
        if (isIdle()) say(words.idle);
      });
      let seen = false;
      try { seen = localStorage.getItem(pageKey) === "1"; } catch { /* Storage is optional. */ }
      if (!seen) open();
      else if (isIdle()) say(words.idle);
    }
    return { say, cancel, init, get active() { return Boolean(current); } };
  }
  globalThis.VoiceGuide = { words, create, hasSignal, lightingMonitor };
})();
