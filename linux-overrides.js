// --- LINUX SPECIFIC OVERRIDES ---

// Wayland & Native Desktop Integration
user_pref("widget.use-xdg-desktop-portal.file-picker", 1);
user_pref("widget.use-xdg-desktop-portal.mime-handler", 1);
user_pref("apz.gtk.pangesture.enabled", true); // Smooth touchpad gestures on GTK

// Hardware Video Decoding (VA-API for Intel/AMD GPUs)
user_pref("media.ffmpeg.vaapi.enabled", true);
user_pref("media.hardware-video-decoding.force-enabled", true);
user_pref("media.rdd-ffmpeg.enabled", true);

// Performance & WebRender
user_pref("gfx.webrender.all", true);
user_pref("layers.gpu-process.enabled", true);
