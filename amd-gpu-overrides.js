// --- AMD GPU OVERRIDES ---
// Detected and applied automatically on Windows and Linux systems with an AMD GPU.
// Optimised for RDNA2+ (RX 6000 series and newer). Older GCN cards may benefit
// from setting gfx.webrender.compositor to false if rendering issues occur.

// WebRender GPU compositor — RDNA2+ handles this reliably
user_pref("gfx.webrender.all", true);

// Hardware video decode via AMF (Windows) or VA-API with mesa-va-drivers (Linux)
user_pref("media.gpu-process-decoder", true);

// GPU-accelerated Canvas2D
user_pref("gfx.canvas.accelerated", true);

// Linux AMD (Mesa VA-API)
user_pref("media.ffmpeg.vaapi.enabled", true);
user_pref("media.rdd-ffmpeg.enabled", true);