(function (root) {
  "use strict";
  const KEY = "glassesEmergencyContact";
  function phone(value) {
    const raw = String(value || "").trim();
    if (!/^[+\d ()-]+$/.test(raw)) return "";
    const normalized = raw.replace(/[ ()-]/g, "");
    return /^\+?\d{6,15}$/.test(normalized) ? normalized : "";
  }
  function tofAlert(reading, now = Date.now()) {
    const mm = Number(reading && reading.mm);
    const age = now - Number(reading && reading.capturedAt);
    if (!Number.isFinite(mm) || !Number.isFinite(age) || mm <= 0 || mm > 400 || age < 0 || age > 1000) return null;
    return {risk_level:"high", direction:"正前方", obstacles:["近处障碍"],
      speech:"注意，前方有近处障碍，先停下，用手杖确认。"};
  }
  function controller(storage, now = Date.now) {
    let pending = null;
    const warnings = new Map();
    function contact() {
      try {
        const item = JSON.parse(storage.getItem(KEY) || "null");
        return item && phone(item.phone) ? {name: String(item.name || "亲友").slice(0, 20), phone: phone(item.phone)} : null;
      } catch (_) { return null; }
    }
    return {
      contact,
      save(name, number) {
        const valid = phone(number);
        if (!valid) throw new Error("请填写有效的亲友电话号码。");
        const item = {name: String(name || "亲友").trim().slice(0, 20), phone: valid};
        storage.setItem(KEY, JSON.stringify(item));
        pending = null;
        return item;
      },
      clear() { storage.removeItem(KEY); pending = null; },
      request() {
        const item = contact();
        pending = item ? {...item, until: now() + 30000} : null;
        return item;
      },
      cancel() { pending = null; },
      confirm() {
        const item = pending;
        pending = null;
        const current = contact();
        if (!item || now() >= item.until || !current || item.phone !== current.phone) return "";
        return "tel:" + item.phone;
      },
      command(text) {
        const value = String(text || "").replace(/[\s，。！？!?]/g, "");
        if (/^(?:帮我|请)?(?:联系亲友|联系家人|打给家人|帮我求助|我要叫人帮忙)$/.test(value)) return "request";
        if (/^(?:确认拨打|确认联系|拨打吧)$/.test(value)) return "confirm";
        if (/^(?:取消求助|不要打|不打了|取消拨打)$/.test(value)) return "cancel";
        return "";
      },
      warning(result) {
        if (!result || result.risk_level !== "high") return false;
        const key = JSON.stringify([result.obstacles || [], result.direction || "未确定"]);
        const previous = warnings.get(key);
        const at = now();
        if (previous !== undefined && at - previous < 5000) return false;
        warnings.set(key, at);
        for (const [entry, time] of warnings) if (at - time > 5000) warnings.delete(entry);
        return true;
      },
    };
  }
  const api = {phone, controller, tofAlert};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Assist = api;
})(globalThis);
