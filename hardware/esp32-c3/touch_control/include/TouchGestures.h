#pragma once
#include <stdint.h>
#if __cplusplus >= 201402L
#define TOUCH_CONSTEXPR constexpr
#else
#define TOUCH_CONSTEXPR
#endif

// Pure gesture state: debounce is performed by the caller. Unsigned times wrap safely.
class TouchGestures {
public:
  static constexpr uint32_t HOLD_MS = 650, DOUBLE_MS = 350;
  bool enabled = true, down = false, held = false;
  TOUCH_CONSTEXPR const char *edge(bool pressed, uint32_t now) {
    down = pressed;
    if (pressed) {
      downAt = now; held = false;
      second = pending && uint32_t(now - releasedAt) <= DOUBLE_MS;
      return nullptr;
    }
    if (held) return enabled ? "voice_stop" : nullptr;
    if (second) {
      pending = false; second = false;
      if (!enabled) return nullptr;
      // The phone owns the mode: its UI may also have changed it.
      return "precise_toggle";
    }
    pending = true; releasedAt = now;
    return nullptr;
  }
  TOUCH_CONSTEXPR const char *tick(uint32_t now) {
    if (down && !held && uint32_t(now - downAt) >= HOLD_MS) {
      held = true; pending = false; second = false;
      return enabled ? "voice_start" : nullptr;
    }
    if (pending && !down && uint32_t(now - releasedAt) > DOUBLE_MS) {
      pending = false; enabled = !enabled;
      return enabled ? "power_on" : "power_off";
    }
    return nullptr;
  }
private:
  bool pending = false, second = false;
  uint32_t downAt = 0, releasedAt = 0;
};
#undef TOUCH_CONSTEXPR
