#include "ui_status.h"

#include "bsp_battery.h"
#include "bsp_display.h"
#include "bsp_pins.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lvgl.h"
#include "passport_icon_asset.h"
#include "ui_battery.h"
#include "ui_charge.h"
#include "ui_idle.h"
#include "usb_standby.h"
#include "vokie_ble.h"
#include <stdio.h>
#include <string.h>

#define UI_BG 0x0B1018
#define UI_PANEL 0x151D28
#define UI_TEAL 0x14B8A6
#define UI_CYAN 0x67E8F9
#define UI_BLUE 0x67D8FF
#define UI_GREEN 0x78E0A4
#define UI_ORANGE 0xFFB454
#define UI_RED 0xFF7180
#define UI_MUTED 0x7F8B9E
#define UI_BATTERY_MUTED 0x646C78

#define UI_CONTENT_X 0
#define UI_CONTENT_W BSP_LCD_W
#define UI_HEADER_Y 258
#define UI_BATTERY_W 78
#define UI_BATTERY_RIGHT_MARGIN 14
#define UI_BATTERY_X (BSP_LCD_W - UI_BATTERY_RIGHT_MARGIN - UI_BATTERY_W)
#define UI_BATTERY_Y 20

#define UI_LOGO_SIZE 64
#define UI_LOGO_X ((BSP_LCD_W - UI_LOGO_SIZE) / 2)
#define UI_LOGO_Y 126
#define UI_RING_SIZE 88
#define UI_RING_X ((BSP_LCD_W - UI_RING_SIZE) / 2)
#define UI_RING_Y (UI_LOGO_Y - (UI_RING_SIZE - UI_LOGO_SIZE) / 2)

#define UI_WAVE_COUNT 5
#define UI_WAVE_Y 206
#define UI_WAVE_BAR_W 5
#define UI_WAVE_GAP 8
#define UI_WAVE_TOTAL_W (UI_WAVE_COUNT * UI_WAVE_BAR_W + (UI_WAVE_COUNT - 1) * UI_WAVE_GAP)
#define UI_WAVE_START_X ((BSP_LCD_W - UI_WAVE_TOTAL_W) / 2)

#define UI_DOT_COUNT 3
#define UI_DOT_SIZE 8
#define UI_DOT_GAP 12
#define UI_DOT_Y 218
#define UI_DOT_TOTAL_W (UI_DOT_COUNT * UI_DOT_SIZE + (UI_DOT_COUNT - 1) * UI_DOT_GAP)
#define UI_DOT_START_X ((BSP_LCD_W - UI_DOT_TOTAL_W) / 2)

#define UI_STATE_Y 48
#define UI_DETAIL_Y 80
#define UI_HINT_FADE_IN_MS 160
#define UI_HINT_FADE_OUT_MS 220
#define UI_HINT_GROUP_X 178
#define UI_HINT_GROUP_Y 126
#define UI_HINT_GROUP_W 42
#define UI_HINT_ROW_H 22

#define UI_BATTERY_POLL_US (20LL * 1000LL * 1000LL)
#define UI_BATTERY_REPORT_INTERVAL_US (60LL * 1000LL * 1000LL)

static lv_obj_t *s_screen;
static lv_obj_t *s_state;
static lv_obj_t *s_detail;
static lv_obj_t *s_pulse_ring;
static lv_obj_t *s_wave_container;
static lv_obj_t *s_wave_bars[UI_WAVE_COUNT];
static lv_obj_t *s_dot_container;
static lv_obj_t *s_think_dots[UI_DOT_COUNT];
static lv_obj_t *s_button_hints;
static lv_obj_t *s_hint_panel;
static lv_obj_t *s_hint_lines[3];
static lv_obj_t *s_hint_labels[3];
static lv_obj_t *s_battery;

static portMUX_TYPE s_state_lock = portMUX_INITIALIZER_UNLOCKED;
static ui_idle_t s_idle;
static uint8_t s_backlight_level;
static bool s_display_sleeping;
static bool s_hints_visible;
static ui_status_hint_t s_displayed_hints;
static ui_status_state_t s_anim_state = UI_STATUS_STARTING;
static bool s_anim_state_valid;
static bool s_charge_anim_active;
static TaskHandle_t s_task;

static const lv_point_precise_t s_hint_all_lines[3][4] = {
    {{220, 137}, {225, 137}, {232, 57}, {238, 57}},
    {{220, 159}, {225, 159}, {232, 159}, {238, 159}},
    {{220, 181}, {225, 181}, {232, 261}, {238, 261}},
};
static const lv_point_precise_t s_hint_single_lines[3][4] = {
    {{220, 159}, {225, 159}, {232, 57}, {238, 57}},
    {{220, 159}, {225, 159}, {232, 159}, {238, 159}},
    {{220, 159}, {225, 159}, {232, 261}, {238, 261}},
};

static lv_obj_t *box(lv_obj_t *parent, int x, int y, int w, int h, uint32_t color,
                     int radius)
{
    lv_obj_t *obj = lv_obj_create(parent);
    lv_obj_remove_flag(obj, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_pos(obj, x, y);
    lv_obj_set_size(obj, w, h);
    lv_obj_set_style_bg_color(obj, lv_color_hex(color), 0);
    lv_obj_set_style_bg_opa(obj, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(obj, 0, 0);
    lv_obj_set_style_radius(obj, radius, 0);
    lv_obj_set_style_pad_all(obj, 0, 0);
    return obj;
}

static lv_obj_t *label(lv_obj_t *parent, const char *text, const lv_font_t *font,
                       uint32_t color, int width)
{
    lv_obj_t *obj = lv_label_create(parent);
    lv_label_set_text(obj, text);
    lv_obj_set_style_text_font(obj, font, 0);
    lv_obj_set_style_text_color(obj, lv_color_hex(color), 0);
    if (width > 0) {
        lv_obj_set_width(obj, width);
        lv_obj_set_style_text_align(obj, LV_TEXT_ALIGN_CENTER, 0);
    }
    return obj;
}

static void set_backlight(uint8_t percent)
{
    if (percent == s_backlight_level) return;
    s_backlight_level = percent;
    bsp_display_backlight(percent);
}

static const char *state_name(ui_status_state_t state)
{
    switch (state) {
    case UI_STATUS_RECORDING: return "LISTENING";
    case UI_STATUS_PROCESSING: return "THINKING";
    case UI_STATUS_SUCCESS: return "SENT";
    case UI_STATUS_ERROR: return "ERROR";
    case UI_STATUS_DISCONNECTED: return "OFFLINE";
    case UI_STATUS_STARTING: return "STARTING";
    default: return "READY";
    }
}

static uint32_t state_color(ui_status_state_t state)
{
    switch (state) {
    case UI_STATUS_RECORDING: return UI_ORANGE;
    case UI_STATUS_PROCESSING: return UI_BLUE;
    case UI_STATUS_SUCCESS: return UI_GREEN;
    case UI_STATUS_ERROR: return UI_RED;
    case UI_STATUS_DISCONNECTED: return UI_MUTED;
    default: return UI_CYAN;
    }
}

// ---------- LVGL 9.5 轻量原生动画回调 ----------

static void anim_set_border_opa(void *obj, int32_t v)
{
    lv_obj_set_style_border_opa((lv_obj_t *)obj, (lv_opa_t)v, 0);
}

static void anim_set_wave_height(void *obj, int32_t h)
{
    lv_obj_t *bar = (lv_obj_t *)obj;
    lv_obj_set_height(bar, h);
    // 居中对称上下伸缩
    lv_obj_set_y(bar, (28 - h) / 2);
}

static void anim_set_dot_opa(void *obj, int32_t v)
{
    lv_obj_set_style_opa((lv_obj_t *)obj, (lv_opa_t)v, 0);
}

static void anim_set_dot_y(void *obj, int32_t y)
{
    lv_obj_set_y((lv_obj_t *)obj, y);
}

static void anim_set_label_opa(void *obj, int32_t v)
{
    lv_obj_set_style_text_opa((lv_obj_t *)obj, (lv_opa_t)v, 0);
}

static const lv_image_dsc_t s_passport_icon = {
    .header = {
        .magic = LV_IMAGE_HEADER_MAGIC,
        .cf = LV_COLOR_FORMAT_NATIVE,
        .w = UI_LOGO_SIZE,
        .h = UI_LOGO_SIZE,
        .stride = UI_LOGO_SIZE * 2,
    },
    .data_size = sizeof(s_passport_icon_data),
    .data = s_passport_icon_data,
};

static void draw_center_icon_and_fx(void)
{
    // 脉冲光环置于图标外围
    s_pulse_ring = lv_obj_create(s_screen);
    lv_obj_remove_style_all(s_pulse_ring);
    lv_obj_remove_flag(s_pulse_ring, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_pos(s_pulse_ring, UI_RING_X, UI_RING_Y);
    lv_obj_set_size(s_pulse_ring, UI_RING_SIZE, UI_RING_SIZE);
    lv_obj_set_style_radius(s_pulse_ring, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(s_pulse_ring, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(s_pulse_ring, 2, 0);
    lv_obj_set_style_border_color(s_pulse_ring, lv_color_hex(UI_CYAN), 0);
    lv_obj_set_style_border_opa(s_pulse_ring, LV_OPA_40, 0);

    // 原创 64x64 发光麦克风+声波图标
    lv_obj_t *mark = lv_image_create(s_screen);
    lv_image_set_src(mark, &s_passport_icon);
    lv_obj_set_pos(mark, UI_LOGO_X, UI_LOGO_Y);

    // 录音动态声波柱（5 根居中对称弹跳）
    s_wave_container = lv_obj_create(s_screen);
    lv_obj_remove_style_all(s_wave_container);
    lv_obj_remove_flag(s_wave_container, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_pos(s_wave_container, UI_WAVE_START_X, UI_WAVE_Y);
    lv_obj_set_size(s_wave_container, UI_WAVE_TOTAL_W, 28);
    for (int i = 0; i < UI_WAVE_COUNT; ++i) {
        s_wave_bars[i] = box(
            s_wave_container,
            i * (UI_WAVE_BAR_W + UI_WAVE_GAP),
            10,
            UI_WAVE_BAR_W,
            8,
            UI_ORANGE,
            3);
    }
    lv_obj_add_flag(s_wave_container, LV_OBJ_FLAG_HIDDEN);

    // 思考波浪圆点（3 颗依次起伏渐亮）
    s_dot_container = lv_obj_create(s_screen);
    lv_obj_remove_style_all(s_dot_container);
    lv_obj_remove_flag(s_dot_container, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_pos(s_dot_container, UI_DOT_START_X, UI_DOT_Y);
    lv_obj_set_size(s_dot_container, UI_DOT_TOTAL_W, 18);
    for (int i = 0; i < UI_DOT_COUNT; ++i) {
        s_think_dots[i] = box(
            s_dot_container,
            i * (UI_DOT_SIZE + UI_DOT_GAP),
            6,
            UI_DOT_SIZE,
            UI_DOT_SIZE,
            UI_BLUE,
            LV_RADIUS_CIRCLE);
    }
    lv_obj_add_flag(s_dot_container, LV_OBJ_FLAG_HIDDEN);
}

static void start_state_animations(ui_status_state_t state)
{
    if (s_anim_state_valid && s_anim_state == state) return;
    s_anim_state = state;
    s_anim_state_valid = true;

    const uint32_t color = state_color(state);
    lv_obj_set_style_border_color(s_pulse_ring, lv_color_hex(color), 0);
    lv_anim_delete(s_pulse_ring, anim_set_border_opa);

    // 1. 脉冲光环呼吸/脉冲动画
    lv_anim_t ring_anim;
    lv_anim_init(&ring_anim);
    lv_anim_set_var(&ring_anim, s_pulse_ring);
    lv_anim_set_exec_cb(&ring_anim, anim_set_border_opa);
    if (state == UI_STATUS_RECORDING) {
        lv_anim_set_values(&ring_anim, LV_OPA_30, LV_OPA_COVER);
        lv_anim_set_duration(&ring_anim, 360);
        lv_anim_set_playback_duration(&ring_anim, 360);
    } else if (state == UI_STATUS_PROCESSING) {
        lv_anim_set_values(&ring_anim, LV_OPA_20, LV_OPA_90);
        lv_anim_set_duration(&ring_anim, 520);
        lv_anim_set_playback_duration(&ring_anim, 520);
    } else if (state == UI_STATUS_ERROR) {
        lv_anim_set_values(&ring_anim, LV_OPA_10, LV_OPA_COVER);
        lv_anim_set_duration(&ring_anim, 240);
        lv_anim_set_playback_duration(&ring_anim, 240);
    } else if (state == UI_STATUS_SUCCESS) {
        lv_anim_set_values(&ring_anim, LV_OPA_COVER, LV_OPA_40);
        lv_anim_set_duration(&ring_anim, 700);
        lv_anim_set_playback_duration(&ring_anim, 700);
    } else {
        // READY / OFFLINE 柔和呼吸
        lv_anim_set_values(&ring_anim, LV_OPA_20, LV_OPA_70);
        lv_anim_set_duration(&ring_anim, 1400);
        lv_anim_set_playback_duration(&ring_anim, 1400);
    }
    lv_anim_set_path_cb(&ring_anim, lv_anim_path_ease_in_out);
    lv_anim_set_repeat_count(&ring_anim, LV_ANIM_REPEAT_INFINITE);
    lv_anim_start(&ring_anim);

    // 2. 录音动态声波柱
    for (int i = 0; i < UI_WAVE_COUNT; ++i) {
        lv_anim_delete(s_wave_bars[i], anim_set_wave_height);
    }
    if (state == UI_STATUS_RECORDING) {
        static const int32_t max_h[UI_WAVE_COUNT] = {18, 26, 28, 24, 16};
        static const uint32_t dur[UI_WAVE_COUNT] = {340, 290, 250, 310, 360};
        lv_obj_remove_flag(s_wave_container, LV_OBJ_FLAG_HIDDEN);
        for (int i = 0; i < UI_WAVE_COUNT; ++i) {
            lv_anim_t a;
            lv_anim_init(&a);
            lv_anim_set_var(&a, s_wave_bars[i]);
            lv_anim_set_exec_cb(&a, anim_set_wave_height);
            lv_anim_set_values(&a, 6, max_h[i]);
            lv_anim_set_duration(&a, dur[i]);
            lv_anim_set_playback_duration(&a, dur[i]);
            lv_anim_set_delay(&a, (uint32_t)(i * 70));
            lv_anim_set_path_cb(&a, lv_anim_path_ease_in_out);
            lv_anim_set_repeat_count(&a, LV_ANIM_REPEAT_INFINITE);
            lv_anim_start(&a);
        }
    } else {
        lv_obj_add_flag(s_wave_container, LV_OBJ_FLAG_HIDDEN);
    }

    // 3. 思考流光圆点
    for (int i = 0; i < UI_DOT_COUNT; ++i) {
        lv_anim_delete(s_think_dots[i], anim_set_dot_opa);
        lv_anim_delete(s_think_dots[i], anim_set_dot_y);
    }
    if (state == UI_STATUS_PROCESSING) {
        lv_obj_remove_flag(s_dot_container, LV_OBJ_FLAG_HIDDEN);
        for (int i = 0; i < UI_DOT_COUNT; ++i) {
            lv_anim_t ay;
            lv_anim_init(&ay);
            lv_anim_set_var(&ay, s_think_dots[i]);
            lv_anim_set_exec_cb(&ay, anim_set_dot_y);
            lv_anim_set_values(&ay, 8, 1);
            lv_anim_set_duration(&ay, 340);
            lv_anim_set_playback_duration(&ay, 340);
            lv_anim_set_delay(&ay, (uint32_t)(i * 120));
            lv_anim_set_path_cb(&ay, lv_anim_path_ease_in_out);
            lv_anim_set_repeat_count(&ay, LV_ANIM_REPEAT_INFINITE);
            lv_anim_start(&ay);

            lv_anim_t ao;
            lv_anim_init(&ao);
            lv_anim_set_var(&ao, s_think_dots[i]);
            lv_anim_set_exec_cb(&ao, anim_set_dot_opa);
            ao.early_apply = 1;
            lv_anim_set_values(&ao, LV_OPA_30, LV_OPA_COVER);
            lv_anim_set_duration(&ao, 340);
            lv_anim_set_playback_duration(&ao, 340);
            lv_anim_set_delay(&ao, (uint32_t)(i * 120));
            lv_anim_set_repeat_count(&ao, LV_ANIM_REPEAT_INFINITE);
            lv_anim_start(&ao);
        }
    } else {
        lv_obj_add_flag(s_dot_container, LV_OBJ_FLAG_HIDDEN);
    }
}

static void draw_button_rail(void)
{
    const uint32_t colors[3] = {UI_ORANGE, UI_BLUE, UI_GREEN};
    const char *actions[3] = {"VOICE", "SEND", "UNDO"};
    s_button_hints = lv_obj_create(s_screen);
    lv_obj_remove_style_all(s_button_hints);
    lv_obj_set_pos(s_button_hints, 0, 0);
    lv_obj_set_size(s_button_hints, BSP_LCD_W, BSP_LCD_H);
    lv_obj_remove_flag(s_button_hints, LV_OBJ_FLAG_SCROLLABLE);
    for (int i = 0; i < 3; ++i) {
        lv_obj_t *line = lv_line_create(s_button_hints);
        s_hint_lines[i] = line;
        lv_obj_remove_style_all(line);
        lv_obj_set_pos(line, 0, 0);
        lv_obj_set_size(line, BSP_LCD_W, BSP_LCD_H);
        lv_line_set_points(line, s_hint_all_lines[i], 4);
        lv_obj_set_style_line_width(line, 1, 0);
        lv_obj_set_style_line_color(line, lv_color_hex(colors[i]), 0);
        lv_obj_set_style_line_opa(line, LV_OPA_50, 0);
        lv_obj_set_style_line_rounded(line, true, 0);
    }
    s_hint_panel = box(s_button_hints, UI_HINT_GROUP_X, UI_HINT_GROUP_Y,
                       UI_HINT_GROUP_W, UI_HINT_ROW_H * 3, UI_PANEL, 7);
    for (int i = 0; i < 3; ++i) {
        lv_obj_t *text = label(s_button_hints, actions[i], &lv_font_montserrat_10,
                               colors[i], UI_HINT_GROUP_W);
        s_hint_labels[i] = text;
        lv_obj_set_pos(text, UI_HINT_GROUP_X, UI_HINT_GROUP_Y +
            i * UI_HINT_ROW_H + (UI_HINT_ROW_H - lv_font_montserrat_10.line_height) / 2);
    }
    lv_obj_add_flag(s_button_hints, LV_OBJ_FLAG_HIDDEN);
}

static void draw_battery(void)
{
    s_battery = label(s_screen, LV_SYMBOL_BATTERY_EMPTY " --%",
                      &lv_font_montserrat_12, UI_BATTERY_MUTED, UI_BATTERY_W);
    lv_obj_set_style_text_align(s_battery, LV_TEXT_ALIGN_RIGHT, 0);
    lv_label_set_long_mode(s_battery, LV_LABEL_LONG_CLIP);
    lv_obj_set_pos(s_battery, UI_BATTERY_X, UI_BATTERY_Y);
}

static void update_charge_anim(bool active)
{
    if (active == s_charge_anim_active) return;
    s_charge_anim_active = active;
    lv_anim_delete(s_battery, anim_set_label_opa);
    if (active) {
        lv_anim_t a;
        lv_anim_init(&a);
        lv_anim_set_var(&a, s_battery);
        lv_anim_set_exec_cb(&a, anim_set_label_opa);
        lv_anim_set_values(&a, LV_OPA_50, LV_OPA_COVER);
        lv_anim_set_duration(&a, 900);
        lv_anim_set_playback_duration(&a, 900);
        lv_anim_set_path_cb(&a, lv_anim_path_ease_in_out);
        lv_anim_set_repeat_count(&a, LV_ANIM_REPEAT_INFINITE);
        lv_anim_start(&a);
    } else {
        lv_obj_set_style_text_opa(s_battery, LV_OPA_COVER, 0);
    }
}

static void set_button_hints_visible(ui_status_hint_t hints)
{
    if (!s_button_hints) return;
    const bool visible = hints != UI_STATUS_HINT_NONE;
    if (visible && hints != s_displayed_hints) {
        const bool all = hints == UI_STATUS_HINT_ALL;
        for (int i = 0; i < 3; ++i) {
            if (hints & (1 << i)) {
                lv_obj_set_y(s_hint_labels[i], UI_HINT_GROUP_Y +
                    (all ? i : 1) * UI_HINT_ROW_H +
                    (UI_HINT_ROW_H - lv_font_montserrat_10.line_height) / 2);
                lv_line_set_points(s_hint_lines[i],
                    all ? s_hint_all_lines[i] : s_hint_single_lines[i], 4);
                lv_obj_remove_flag(s_hint_labels[i], LV_OBJ_FLAG_HIDDEN);
                lv_obj_remove_flag(s_hint_lines[i], LV_OBJ_FLAG_HIDDEN);
            } else {
                lv_obj_add_flag(s_hint_labels[i], LV_OBJ_FLAG_HIDDEN);
                lv_obj_add_flag(s_hint_lines[i], LV_OBJ_FLAG_HIDDEN);
            }
        }
        lv_obj_set_y(s_hint_panel, UI_HINT_GROUP_Y + (all ? 0 : UI_HINT_ROW_H));
        lv_obj_set_height(s_hint_panel, (all ? 3 : 1) * UI_HINT_ROW_H);
        s_displayed_hints = hints;
    }
    if (visible == s_hints_visible) return;
    s_hints_visible = visible;
    lv_anim_delete(s_button_hints, NULL);
    if (visible) {
        lv_obj_remove_flag(s_button_hints, LV_OBJ_FLAG_HIDDEN);
        lv_obj_move_foreground(s_button_hints);
        lv_obj_set_style_opa(s_button_hints, LV_OPA_TRANSP, 0);
        lv_obj_fade_in(s_button_hints, UI_HINT_FADE_IN_MS, 0);
    } else {
        lv_obj_fade_out(s_button_hints, UI_HINT_FADE_OUT_MS, 0);
    }
}

static void render_state(const ui_idle_t *state, ui_status_hint_t hints)
{
    const uint32_t color = state_color(state->state);
    lv_label_set_text(s_state, state_name(state->state));
    lv_obj_set_style_text_color(s_state, lv_color_hex(color), 0);
    lv_label_set_text(s_detail, state->message[0] ? state->message : "Ready");
    start_state_animations(state->state);
    set_button_hints_visible(hints);
    lv_obj_set_style_opa(s_screen, LV_OPA_COVER, 0);
}

static ui_idle_t snapshot(void)
{
    taskENTER_CRITICAL(&s_state_lock);
    const ui_idle_t state = s_idle;
    taskEXIT_CRITICAL(&s_state_lock);
    return state;
}

static void status_task(void *arg)
{
    (void)arg;
    ui_charge_detector_t charge_det;
    ui_charge_detector_init(&charge_det);
    int64_t next_battery_us = 0;
    int64_t next_report_us = 0;
    int battery_soc = -1, battery_mv = -1;
    int last_reported_soc = -99;
    bool last_reported_charging = false;
    bool battery_dirty = true;
    uint32_t rendered_revision = 0;
    ui_status_hint_t rendered_hints = UI_STATUS_HINT_NONE;

    for (;;) {
        const ui_idle_t state = snapshot();
        const int64_t now_us = esp_timer_get_time();
        const uint8_t brightness = ui_idle_brightness(&state, now_us);
        const ui_status_hint_t hints = ui_idle_hints(&state, now_us);
        bool retry = false;

        if (brightness) {
            // 先唤醒面板 SLPIN->SLPOUT，再开背光并恢复 LVGL 渲染与动画。
            if (s_display_sleeping) {
                (void)bsp_display_set_sleep(false);
                s_display_sleeping = false;
            }
            if (bsp_lvgl_lock(100)) {
                set_backlight(brightness);
                ESP_ERROR_CHECK(bsp_lvgl_set_paused(false));
                if (state.revision != rendered_revision || hints != rendered_hints) {
                    render_state(&state, hints);
                    rendered_revision = state.revision;
                    rendered_hints = hints;
                }
                bsp_lvgl_unlock();
            } else {
                retry = true;
            }
        } else {
            // 息屏：先停 LVGL 刷新与动画，再将 ST7789 面板置入 SLPIN 深度省电态。
            if (bsp_lvgl_lock(100)) {
                ESP_ERROR_CHECK(bsp_lvgl_set_paused(true));
                set_backlight(0);
                bsp_lvgl_unlock();
            } else {
                retry = true;
            }
            if (!s_display_sleeping && !retry) {
                (void)bsp_display_set_sleep(true);
                s_display_sleeping = true;
            }
        }

        if (now_us >= next_battery_us) {
            battery_soc = bsp_battery_soc();
            battery_mv = bsp_battery_mv();
            const bool usb = usb_standby_is_attached();
            const bool charge_changed = ui_charge_detector_update(
                &charge_det, battery_soc, battery_mv, usb);
            battery_dirty = true;
            next_battery_us = esp_timer_get_time() + UI_BATTERY_POLL_US;

            // 检测到新插入充电线且当前空闲时，短暂唤醒屏幕提示 Charging。
            if (charge_changed && charge_det.charging && !ui_idle_active(&state)) {
                char msg[40];
                if (charge_det.full) {
                    snprintf(msg, sizeof(msg), "Charged 100%%");
                } else if (battery_soc >= 0 && battery_soc <= 100) {
                    snprintf(msg, sizeof(msg), "Charging %d%%", battery_soc);
                } else {
                    snprintf(msg, sizeof(msg), "Charging");
                }
                taskENTER_CRITICAL(&s_state_lock);
                ui_idle_set_state(&s_idle, s_idle.state, msg, esp_timer_get_time());
                taskEXIT_CRITICAL(&s_state_lock);
            }

            // 电量/充电变化或每 60 秒向电脑端同步一次（旧版主机安全忽略）。
            const bool should_report =
                charge_changed ||
                (battery_soc != last_reported_soc) ||
                (charge_det.charging != last_reported_charging) ||
                (now_us >= next_report_us);
            if (should_report) {
                vokie_ble_report_battery(battery_soc, battery_mv, charge_det.charging, usb);
                last_reported_soc = battery_soc;
                last_reported_charging = charge_det.charging;
                next_report_us = esp_timer_get_time() + UI_BATTERY_REPORT_INTERVAL_US;
            }
        }

        if (brightness && battery_dirty) {
            if (bsp_lvgl_lock(100)) {
                static const char *const icons[] = {
                    LV_SYMBOL_BATTERY_EMPTY, LV_SYMBOL_BATTERY_1,
                    LV_SYMBOL_BATTERY_2, LV_SYMBOL_BATTERY_3, LV_SYMBOL_BATTERY_FULL,
                };
                const ui_battery_view_t view = ui_battery_view_ex(
                    battery_soc, battery_mv, charge_det.charging, charge_det.full);
                const char *glyph = view.charging ? LV_SYMBOL_CHARGE : icons[view.bars];
                const uint32_t color = view.charging
                    ? UI_GREEN
                    : (view.low ? UI_RED : UI_BATTERY_MUTED);
                lv_label_set_text_fmt(s_battery, "%s %s", glyph, view.text);
                lv_obj_set_style_text_color(s_battery, lv_color_hex(color), 0);
                update_charge_anim(view.charging && !view.full);
                battery_dirty = false;
                bsp_lvgl_unlock();
            } else {
                retry = true;
            }
        }

        const int64_t after_work_us = esp_timer_get_time();
        int64_t delay_us = ui_idle_wait_us(&state, after_work_us, next_battery_us);
        if (ui_idle_brightness(&state, after_work_us) != brightness ||
            ui_idle_hints(&state, after_work_us) != hints) delay_us = 0;
        if (retry && delay_us > 20000) delay_us = 20000;
        TickType_t ticks = pdMS_TO_TICKS((delay_us + 999) / 1000);
        ulTaskNotifyTake(pdTRUE, ticks ? ticks : 1);
    }
}

void ui_status_init(void)
{
    if (s_screen || !bsp_lvgl_lock(1000)) return;
    const int64_t now = esp_timer_get_time();
    s_idle = (ui_idle_t){
        .state = UI_STATUS_STARTING, .hints = UI_STATUS_HINT_ALL,
        .last_touch_us = now, .hints_deadline_us = now + UI_HINT_TIMEOUT_US,
        .revision = 1,
    };
    s_screen = lv_obj_create(NULL);
    lv_obj_remove_style_all(s_screen);
    lv_obj_set_style_bg_color(s_screen, lv_color_hex(UI_BG), 0);
    lv_obj_set_style_bg_opa(s_screen, LV_OPA_COVER, 0);

    // 底部品牌标题使用内置完整 ASCII 字体（不再依赖子集字体）
    lv_obj_t *caption = label(s_screen, "Passport Voice",
                              &lv_font_montserrat_20, UI_MUTED, UI_CONTENT_W);
    lv_obj_set_style_text_letter_space(caption, 1, 0);
    lv_obj_set_pos(caption, UI_CONTENT_X, UI_HEADER_Y);

    draw_center_icon_and_fx();
    draw_button_rail();
    draw_battery();

    s_state = label(s_screen, "", &lv_font_montserrat_20, UI_CYAN, UI_CONTENT_W);
    lv_obj_set_pos(s_state, UI_CONTENT_X, UI_STATE_Y);
    s_detail = lv_label_create(s_screen);
    lv_obj_set_style_text_font(s_detail, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_detail, lv_color_hex(UI_MUTED), 0);
    lv_obj_set_style_text_align(s_detail, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_width(s_detail, UI_CONTENT_W);
    lv_label_set_long_mode(s_detail, LV_LABEL_LONG_DOT);
    lv_obj_set_pos(s_detail, UI_CONTENT_X, UI_DETAIL_Y);

    lv_screen_load(s_screen);
    render_state(&s_idle, UI_STATUS_HINT_ALL);
    set_backlight(ui_idle_brightness(&s_idle, now));
    bsp_lvgl_unlock();

    if (xTaskCreate(status_task, "ui_status", 3584, NULL, 2, &s_task) != pdPASS) {
        ESP_LOGE("ui_status", "Failed to start status worker");
    }
}

void ui_status_touch(ui_status_hint_t hint)
{
    if (hint != UI_STATUS_HINT_VOICE && hint != UI_STATUS_HINT_SEND &&
        hint != UI_STATUS_HINT_UNDO && hint != UI_STATUS_HINT_ALL) return;
    taskENTER_CRITICAL(&s_state_lock);
    ui_idle_touch(&s_idle, hint, esp_timer_get_time());
    taskEXIT_CRITICAL(&s_state_lock);
    if (s_task) xTaskNotifyGive(s_task);
}

void ui_status_set_state(ui_status_state_t state, const char *message)
{
    taskENTER_CRITICAL(&s_state_lock);
    const bool changed = ui_idle_set_state(&s_idle, state, message, esp_timer_get_time());
    taskEXIT_CRITICAL(&s_state_lock);
    if (changed && s_task) xTaskNotifyGive(s_task);
}
