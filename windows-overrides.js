// --- WINDOWS SPECIFIC OVERRIDES ---

// GPU, Viddeo, and frame pacing
user_pref("media.hardware-video-decoding.force-enabled", true);

// Crisp Font Rendering (ClearType)
user_pref("gfx.font_rendering.cleartype_params.rendering_mode", 5);
user_pref("gfx.font_rendering.cleartype_params.enhanced_contrast", 50);

// Optional: Edge-like Smoothfox Scrolling for Mouse Wheels
//user_pref("general.smoothScroll.msdPhysics.enabled", true);
//user_pref("mousewheel.default.delta_multiplier_y", 275); // Adjust 250-300 to taste