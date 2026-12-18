// --- APPLE SILICON OVERRIDES ---
// Applied automatically on Macs with M-series chips (M1, M2, M3, and variants).
// These prefs supplement mac-overrides.js and are tuned for the unified memory
// architecture and Apple's GPU/media engine.

// Metal-backed WebRender compositor — fully supported on Apple Silicon
user_pref("gfx.webrender.compositor", true);
user_pref("gfx.webrender.compositor.support-low-power", true); // GPU low-power tier for background tabs
user_pref("gfx.core-animation.specialize-video", true);        // Specialized video layer via Core Animation

// Battery efficiency via the GPU low-power mode
user_pref("power.low_power_mode.enabled", true);

// Disable cache disk
user_pref("browser.cache.disk.enable", false);
