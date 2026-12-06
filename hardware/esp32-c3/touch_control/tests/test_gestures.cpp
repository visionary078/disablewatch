#include "../include/TouchGestures.h"
constexpr bool is(const char *a, const char *b) {
  if (!a || !b) return a == b;
  while (*a && *b) { if (*a++ != *b++) return false; }
  return *a == *b;
}
constexpr bool double_toggle() {
  TouchGestures g;
  g.edge(true, 100); g.edge(false, 180);
  if (g.tick(300) || !g.enabled) return false;
  g.edge(true, 320);
  if (!is(g.edge(false, 400), "precise_toggle") || !g.enabled) return false;
  if (g.tick(800)) return false;
  g.edge(true, 1000); g.edge(false, 1080); g.edge(true, 1200);
  return is(g.edge(false, 1280), "precise_toggle") && g.enabled;
}
constexpr bool single_power() {
  TouchGestures g;
  g.edge(true, 0); g.edge(false, 80);
  if (g.tick(430) || !g.enabled) return false;
  if (!is(g.tick(431), "power_off") || g.enabled) return false;
  g.edge(true, 1000); g.edge(false, 1080);
  return is(g.tick(1431), "power_on") && g.enabled;
}
constexpr bool hold_and_second_hold() {
  TouchGestures g;
  g.edge(true, 100);
  if (g.tick(749)) return false;
  if (!is(g.tick(750), "voice_start") || g.tick(900)) return false;
  if (!is(g.edge(false, 1000), "voice_stop") || g.tick(1500)) return false;
  // A short tap followed by a held second press is voice input, never standby.
  g.edge(true, 2000); g.edge(false, 2080); g.edge(true, 2200);
  if (!is(g.tick(2850), "voice_start")) return false;
  return is(g.edge(false, 3000), "voice_stop") && g.enabled;
}
constexpr bool timer_wrap_and_standby() {
  TouchGestures g;
  g.edge(true, 0xfffffff0U); g.edge(false, 0xfffffff8U);
  if (!is(g.tick(400), "power_off")) return false;
  g.edge(true, 500);
  if (g.tick(1150) || g.edge(false, 1200)) return false;
  return !g.enabled;
}
static_assert(double_toggle(), "double tap must toggle precision without triggering standby");
static_assert(single_power(), "single tap must wait for the double-tap window");
static_assert(hold_and_second_hold(), "hold starts once and release stops without a short tap");
static_assert(timer_wrap_and_standby(), "timers wrap and standby never starts the microphone");
