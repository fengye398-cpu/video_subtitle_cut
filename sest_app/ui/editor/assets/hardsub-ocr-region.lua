-- SubtitleLearn: select a video region for hard-subtitle OCR.
-- This script draws an OSD selection box and reports normalized percentages
-- (x, y, w, h) back to the editor. It temporarily hides an active subtitle
-- mask so the hard subtitles remain visible while selecting.

local selecting = false
local initial = nil
local pending = nil
local first = nil
local cursor = nil
local mask_was_enabled = false
local assdraw = require 'mp.assdraw'
local last_escape_at = 0
local dbg

local function mask_filter()
    local vf = mp.get_property_native("vf")
    if type(vf) ~= "table" then return nil end
    for _, f in ipairs(vf) do
        if f.label == "vsa-mask" then return f end
    end
    return nil
end

local function suspend_mask()
    mask_was_enabled = false
    local f = mask_filter()
    if f and f.enabled then
        mask_was_enabled = true
        mp.commandv("vf", "toggle", "@vsa-mask")
        dbg("temporarily hid subtitle mask for OCR selection")
    end
end

local function restore_mask()
    if not mask_was_enabled then return end
    mask_was_enabled = false
    local f = mask_filter()
    if f and not f.enabled then
        mp.commandv("vf", "toggle", "@vsa-mask")
        dbg("restored subtitle mask after OCR selection")
    end
end

dbg = function(msg)
    local home = os.getenv("USERPROFILE") or ""
    if home == "" then return end
    local f = io.open(home .. "/.video_subtitle_app/logs/hardsub_ocr_debug.log", "a")
    if not f then return end
    f:write(string.format("%s %s\n", os.date("%H:%M:%S"), msg))
    f:close()
end

local function clamp_region(x, y, w, h)
    x = tonumber(x)
    y = tonumber(y)
    w = tonumber(w)
    h = tonumber(h)
    if not (x and y and w and h) then return nil end
    x = math.max(0, math.min(95, x))
    y = math.max(0, math.min(95, y))
    w = math.max(1, math.min(100 - x, w))
    h = math.max(1, math.min(100 - y, h))
    return {x = x, y = y, w = w, h = h}
end

local function display_rect()
    local ow, oh = mp.get_osd_size()
    -- osd-dimensions includes the actual video area and panscan/crop margins.
    -- With panscan=1 the margins can be negative (video larger than the OSD);
    -- using aspect-fit here would make the selection box stop short of the
    -- window edges.
    local od = mp.get_property_native("osd-dimensions")
    if type(od) == "table" then
        local dw = tonumber(od.w)
        local dh = tonumber(od.h)
        if dw and dh and dw > 0 and dh > 0 then
            local ml = tonumber(od.ml) or 0
            local mr = tonumber(od.mr) or 0
            local mt = tonumber(od.mt) or 0
            local mb = tonumber(od.mb) or 0
            local width = dw - ml - mr
            local height = dh - mt - mb
            if width > 0 and height > 0 then
                return {
                    ow = dw, oh = dh,
                    left = ml, top = mt,
                    width = width, height = height,
                }
            end
        end
    end
    local vp = mp.get_property_native("video-out-params")
    if not vp then return nil end
    local dw, dh = tonumber(vp.dw) or tonumber(vp.w), tonumber(vp.dh) or tonumber(vp.h)
    if not dw or not dh or dw <= 0 or dh <= 0 then return nil end
    local scale = math.min(ow / dw, oh / dh)
    local vw, vh = dw * scale, dh * scale
    return {
        ow = ow, oh = oh,
        left = (ow - vw) / 2, top = (oh - vh) / 2,
        width = vw, height = vh,
    }
end

local EDGE_SNAP_PX = 8

local function point_to_frac(x, y)
    local d = display_rect()
    if not d then return nil end
    local fx = (x - d.left) / d.width
    local fy = (y - d.top) / d.height
    fx = math.max(0, math.min(1, fx))
    fy = math.max(0, math.min(1, fy))
    local sx, sy = EDGE_SNAP_PX / d.width, EDGE_SNAP_PX / d.height
    if fx <= sx then fx = 0 elseif fx >= 1 - sx then fx = 1 end
    if fy <= sy then fy = 0 elseif fy >= 1 - sy then fy = 1 end
    return fx, fy
end

local function draw_box(x, y, w, h)
    local d = display_rect()
    if not d then return end
    local px1 = d.left + x * d.width
    local py1 = d.top + y * d.height
    local px2 = px1 + w * d.width
    local py2 = py1 + h * d.height
    local a = assdraw.ass_new()
    a:new_event()
    a:pos(0, 0)
    a:append("{\\bord2\\shad0\\3c&HD06F2F&\\3a&H00&\\1a&HFF&}")
    a:draw_start()
    a:rect_cw(px1, py1, px2, py2)
    a:draw_stop()
    mp.set_osd_ass(d.ow, d.oh, a.text)
end

local function draw_pending()
    if pending then
        draw_box(pending.x / 100, pending.y / 100,
                 pending.w / 100, pending.h / 100)
    end
end

local function draw_first()
    if not first or not cursor then return end
    local x1, y1 = point_to_frac(first.x, first.y)
    local x2, y2 = point_to_frac(cursor.x, cursor.y)
    if not x1 or not x2 then return end
    draw_box(math.min(x1, x2), math.min(y1, y2),
             math.abs(x2 - x1), math.abs(y2 - y1))
end

local function clear_osd()
    mp.set_osd_ass(1280, 720, "")
end

local function unbind()
    for _, key in ipairs({"MOUSE_MOVE", "MOUSE_BTN0", "ENTER", "KP_ENTER", "r", "ESC"}) do
        mp.remove_key_binding("vsa-ocr-region-" .. key)
    end
end

local function finish_selection()
    if not pending then
        mp.osd_message("请先框选 OCR 区域", 2)
        return
    end
    local r = clamp_region(pending.x, pending.y, pending.w, pending.h)
    if not r then
        mp.osd_message("OCR 区域无效，请重新框选", 2)
        return
    end
    selecting = false
    restore_mask()
    unbind()
    clear_osd()
    mp.commandv("script-message", "vsa-ocr-region",
                string.format("%.2f", r.x), string.format("%.2f", r.y),
                string.format("%.2f", r.w), string.format("%.2f", r.h))
    dbg(string.format("commit x=%.2f y=%.2f w=%.2f h=%.2f",
                      r.x, r.y, r.w, r.h))
    mp.osd_message("硬字幕 OCR：开始识别", 1.2)
end

local function abort_selection(notify)
    local was_selecting = selecting
    selecting = false
    initial = nil
    pending = nil
    first = nil
    cursor = nil
    unbind()
    clear_osd()
    restore_mask()
    if notify and was_selecting then
        mp.commandv("script-message", "vsa-ocr-region-cancel")
    end
    dbg("cancel")
end

local function on_move()
    if not selecting or not first then return end
    local x, y = mp.get_mouse_pos()
    cursor = {x = x, y = y}
    draw_first()
end

local function on_click()
    if not selecting then return end
    local x, y = mp.get_mouse_pos()
    if not first then
        first = {x = x, y = y}
        cursor = {x = x, y = y}
        pending = nil
        draw_first()
        mp.osd_message("点击终点完成框选；Esc 取消", 2)
        return
    end
    cursor = {x = x, y = y}
    local x1, y1 = point_to_frac(first.x, first.y)
    local x2, y2 = point_to_frac(cursor.x, cursor.y)
    if not x1 or not x2 then abort_selection(true); return end
    local x0, y0 = math.min(x1, x2), math.min(y1, y2)
    local w, h = math.abs(x2 - x1), math.abs(y2 - y1)
    if w < 0.02 or h < 0.02 then
        mp.osd_message("框选区域太小，请重新点击起点", 2)
        first = nil
        cursor = nil
        draw_pending()
        return
    end
    pending = {x = x0 * 100, y = y0 * 100, w = w * 100, h = h * 100}
    first = nil
    cursor = nil
    draw_pending()
    mp.osd_message("Enter 开始 OCR；R 重新框选；Esc 取消", 3)
    dbg(string.format("pending x=%.2f y=%.2f w=%.2f h=%.2f",
                      pending.x, pending.y, pending.w, pending.h))
end

local function on_enter()
    if not selecting then return end
    if pending then
        finish_selection()
    else
        mp.osd_message("请先点击画面框选 OCR 区域", 2)
    end
end

local function on_reset()
    if not selecting then return end
    initial = nil
    pending = nil
    first = nil
    cursor = nil
    clear_osd()
    mp.osd_message("请点击画面起点，再点击终点；Esc 取消", 2.5)
    dbg("reset selection")
end

local function on_escape()
    if not selecting then return end
    local now = os.clock()
    if now - last_escape_at < 0.4 then return end
    last_escape_at = now
    abort_selection(true)
end

local function start_selection(x, y, w, h)
    if selecting then abort_selection(false) end
    selecting = true
    suspend_mask()
    initial = clamp_region(x, y, w, h)
    pending = initial
    first = nil
    cursor = nil
    mp.add_forced_key_binding("MOUSE_MOVE", "vsa-ocr-region-MOUSE_MOVE", on_move)
    mp.add_forced_key_binding("MOUSE_BTN0", "vsa-ocr-region-MOUSE_BTN0", on_click)
    mp.add_forced_key_binding("ENTER", "vsa-ocr-region-ENTER", on_enter)
    mp.add_forced_key_binding("KP_ENTER", "vsa-ocr-region-KP_ENTER", on_enter)
    mp.add_forced_key_binding("r", "vsa-ocr-region-r", on_reset)
    mp.add_forced_key_binding("ESC", "vsa-ocr-region-ESC", on_escape)
    if initial then
        draw_pending()
        mp.osd_message("硬字幕 OCR：Enter 使用当前区域；点击画面重新框选；Esc 取消", 4)
        dbg(string.format("start with initial x=%.2f y=%.2f w=%.2f h=%.2f",
                          initial.x, initial.y, initial.w, initial.h))
    else
        clear_osd()
        mp.osd_message("硬字幕 OCR：点击起点，再点击终点；Esc 取消", 3)
        dbg("start without initial")
    end
end

mp.register_script_message("vsa-ocr-region-start", function(x, y, w, h)
    start_selection(x, y, w, h)
end)

mp.register_script_message("vsa-ocr-region-cancel", function()
    abort_selection(false)
end)

mp.register_event("end-file", function()
    if selecting then abort_selection(true) end
end)
