(() => {
  const el = id => document.getElementById(id);
  let shownFrame = -1;
  let loadingFrame = false;
  let stopped = false;
  let portsLoaded = false;
  const gestures = { precise_start: "双击：精确识别开始", precise_cancel: "双击：精确识别已取消", voice_start: "长按：语音输入开始", voice_stop: "松开：语音输入结束", power_off: "短按：进入待机", power_on: "短按：恢复工作" };
  const age = ms => ms < 0 ? "尚未收到" : `${(ms / 1000).toFixed(1)} 秒前`;
  function badge(id, text, state) { el(id).textContent = text; el(id).dataset.state = state; }
  function unavailable() {
    badge("connection", "调试服务未连接", "error");
    badge("camera-state", "连接中断", "stale");
    badge("tof-state", "连接中断", "stale");
    badge("button-state", "连接中断", "stale");
    el("preview").parentElement.dataset.stale = "true";
    el("tof").textContent = "—";
    el("touch").textContent = "状态未知";
    el("touch").dataset.pressed = "false";
    el("voice").textContent = "连接中断，无法获知语音状态";
  }
  async function poll() {
    try {
      const res = await fetch("/status", { cache: "no-store", signal: AbortSignal.timeout(3500) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const s = await res.json();
      badge("connection", s.bench_mode ? "电脑硬件台已连接" : "手机中转已连接", "ok");
      if (s.serial) {
        el("serial-panel").hidden = false; el("serial-logs").hidden = false;
        if (!portsLoaded) { portsLoaded = true; await loadPorts(s.serial); }
        for (const role of ["touch", "tof"]) {
          const device = s.serial[role];
          el(`serial-${role}-state`).textContent = `${device.port || "未选择串口"} · ${device.connected ? "USB 已连接" : device.error || "未连接"}`;
          el(`${role}-log`).textContent = device.lines.length ? device.lines.join("\n") : "等待输出";
          el(`${role}-log`).scrollTop = el(`${role}-log`).scrollHeight;
        }
      }
      el("say-form").hidden = Boolean(s.bench_mode);
      el("speaker-link").hidden = Boolean(s.bench_mode);
      el("gesture").textContent = gestures[s.control_action] || "还没有触摸动作";
      el("power-state").textContent = s.device_enabled === false ? "设备状态：软件待机（仍通电）" : "设备状态：工作";
      const frameFresh = s.has_frame && s.frame_age_ms >= 0 && s.frame_age_ms <= 5000;
      badge("camera-state", !s.has_frame ? "等待画面" : frameFresh ? "画面在线" : "画面过期", frameFresh ? "ok" : "stale");
      el("preview").parentElement.dataset.stale = String(!frameFresh);
      el("camera-detail").textContent = `${age(s.frame_age_ms)} · ${s.frame_bytes || 0} 字节 · 第 ${s.frame_seq || 0} 帧`;
      if (s.has_frame && s.frame_seq !== shownFrame && !loadingFrame) {
        loadingFrame = true;
        const image = el("preview");
        const next = s.frame_seq;
        image.onload = () => { shownFrame = next; loadingFrame = false; image.hidden = false; el("camera-empty").hidden = true; };
        image.onerror = () => { loadingFrame = false; badge("camera-state", "画面读取失败", "error"); };
        image.src = `/frame.jpg?seq=${next}`;
      }
      badge("tof-state", s.tof_fresh ? "测距在线" : s.tof_quality && s.tof_data_fresh && !s.tof_quality.valid ? "数据到达 · 目标无效" : s.tof_mm == null ? "等待测距" : "读数过期", s.tof_fresh ? "ok" : "stale");
      el("tof").textContent = s.tof_fresh ? String(s.tof_mm) : "—";
      el("tof-detail").textContent = `${s.tof_source || ""} · ${age(s.tof_age_ms)}${!s.tof_fresh && s.tof_mm != null ? ` · 上次 ${s.tof_mm} mm` : ""}`;
      el("tof-error").textContent = s.tof_error || (s.tof_quality && !s.tof_quality.valid ? "当前没有有效测距目标；等待下一次真实读数" : "");
      drawChart(s.tof_history || []);
      const zoneGrid = el("tof-zones"); zoneGrid.replaceChildren();
      for (const [i, zone] of ((s.tof_quality && s.tof_quality.zones) || []).entries()) {
        const cell = document.createElement("div");
        cell.className = "zone" + ([5, 6, 9, 10].includes(i) ? " center" : "");
        cell.dataset.valid = String(s.tof_data_fresh !== false && [5, 9].includes(zone.status) && zone.mm > 0 && zone.targets > 0);
        cell.textContent = `${zone.mm} mm`;
        const state = document.createElement("small"); state.textContent = `区${i} · 状态${zone.status}`; cell.append(state);
        zoneGrid.append(cell);
      }
      badge("button-state", s.button_fresh ? "触摸在线" : "等待心跳", s.button_fresh ? "ok" : "stale");
      el("touch").dataset.pressed = String(Boolean(s.button_fresh && s.button_pressed));
      el("touch").textContent = !s.button_fresh ? "状态未知" : s.button_pressed ? "已触摸" : "已松开";
      el("presses").textContent = s.button_seq >= 0 ? String(s.button_presses) : "—";
      el("button-detail").textContent = `${s.button_source || ""} · ${age(s.button_age_ms)} · 序号 ${s.button_seq}`;
      el("voice").textContent = s.voice_status || "未启用手机麦克风";
      el("inference").textContent = s.bench_mode ? "本地 USB / HTTP 联调；不调用模型、不录音" : s.busy ? "云端识别中" : s.camera_on ? "持续识别中" : "等待语音任务；画面仍可预览";
      el("speech").textContent = s.speech || "还没有识别结果";
      el("raw").textContent = JSON.stringify(s, null, 2);
    } catch (_) { unavailable(); }
    finally { if (!stopped) setTimeout(poll, 500); }
  }
  el("say-form").addEventListener("submit", async event => {
    event.preventDefault();
    const button = event.target.querySelector("button");
    const spoken = el("spoken").value.trim();
    if (!spoken) return;
    button.disabled = true;
    try {
      const res = await fetch("/say", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ spoken_text: spoken }), signal: AbortSignal.timeout(5000) });
      const data = await res.json();
      el("send-state").textContent = res.ok ? "已发送，请在播报页听结果。" : (data.error || `发送失败 ${res.status}`);
    } catch (_) { el("send-state").textContent = "发送失败，请检查手机中转连接。"; }
    finally { button.disabled = false; }
  });
  async function loadPorts(current) {
    try {
      const r = await fetch("/ports", { signal: AbortSignal.timeout(3000) });
      if (!r.ok) throw new Error("无法读取串口列表");
      const data = await r.json();
      for (const role of ["touch", "tof"]) {
        const select = el(`${role}-port`);
        const chosen = select.value || (current && current[role].port) || "";
        select.replaceChildren();
        const empty = document.createElement("option"); empty.value = ""; empty.textContent = "选择串口"; select.append(empty);
        for (const p of data.ports) {
          const option = document.createElement("option"); option.value = p.port; option.textContent = `${p.port} · ${p.description}`; select.append(option);
        }
        select.value = chosen;
      }
    } catch (e) { el("serial-message").textContent = e.message; portsLoaded = false; }
  }
  async function setSerial(role, port) {
    try {
      const r = await fetch("/serial/control", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role, port }), signal: AbortSignal.timeout(5000) });
      const body = await r.json();
      el("serial-message").textContent = r.ok ? `${role === "tof" ? "测距" : "触摸"}：${port ? "正在连接 " + port : "已断开"}` : body.error;
    } catch (e) { el("serial-message").textContent = `串口操作失败：${e.message}`; }
  }
  el("refresh-ports").addEventListener("click", () => loadPorts());
  for (const form of document.querySelectorAll("form[data-role]")) form.addEventListener("submit", event => { event.preventDefault(); setSerial(form.dataset.role, el(`${form.dataset.role}-port`).value); });
  for (const button of document.querySelectorAll("button[data-disconnect]")) button.addEventListener("click", () => setSerial(button.dataset.disconnect, ""));
  function drawChart(samples) {
    const canvas = el("tof-chart"), ctx = canvas.getContext("2d");
    const width = canvas.clientWidth || 200;
    canvas.width = width * 2; canvas.height = 180; ctx.scale(2, 2);
    const values = samples.filter(s => s.age_ms < 30000);
    if (values.length < 2) { ctx.fillStyle = "#aabbb4"; ctx.font = "12px sans-serif"; ctx.fillText("等待连续测距数据", 8, 45); return; }
    const low = Math.min(...values.map(s => s.mm)), high = Math.max(...values.map(s => s.mm));
    ctx.strokeStyle = "#9ce3c2"; ctx.lineWidth = 2; ctx.beginPath();
    values.forEach((s, i) => { const x = 8 + i * (width - 16) / (values.length - 1), y = 68 - (s.mm - low) / Math.max(high - low, 1) * 50; i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    ctx.stroke(); ctx.fillStyle = "#aabbb4"; ctx.font = "11px sans-serif"; ctx.fillText(`${low}–${high} mm · 最近 30 秒`, 8, 86);
  }
  window.addEventListener("pagehide", () => { stopped = true; });
  window.addEventListener("pageshow", event => { if (event.persisted) { stopped = false; poll(); } });
  poll();
})();
