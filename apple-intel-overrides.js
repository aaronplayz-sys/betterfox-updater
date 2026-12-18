// --- APPLE INTEL OVERRIDES ---
// Applied automatically on Intel-based Macs (pre-2020 models). Not been tested on Apple Silicon, but should be safe as WebRender is enabled by default there.

// WebRender is stable on most Intel Mac GPUs
user_pref("gfx.webrender.all", true);

// Disable low power mode — efficiency cores aren't available on Intel Macs,
// making this setting less effective than it is on Apple Silicon
user_pref("power.low_power_mode.enabled", false);

// Disaable AV1 hardware decoding on Intel Macs, as it can cause issues with some GPUs
user_pref("media.av1.enabled", false);

// Enable GPU process for better performance and stability on Intel Macs
user_pref("layers.gpu-process.enabled", true);