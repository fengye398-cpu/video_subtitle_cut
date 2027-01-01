-- SubtitleLearn: select and edit a video region for hard-subtitle OCR.
-- The editor forwards pointer press/move/release as script messages; this
-- script draws an OSD box with handles and reports normalized percentages
-- (x, y, w, h) back to the editor on Enter. It temporarily hides an active
-- subtitle mask so the hard subtitles remain visible while selecting.

local selecting = false
local pending = nil
local first = nil
local cursor = nil
local dragging = nil
local pointer_down = false
local press_start = nil
local press_moved = false
local press_second = false
local cursor_sent = nil
local mask_was_enabled = false
local assdraw = require 'mp.assdraw'
local last_escape_at = 0
local dbg

local MIN_BOX = 2.0
local HANDLE_HIT_PX = 9
local EDGE_HIT_PX = 6
local DRAG_START_PX = 4
local HANDLE_RADIUS = 7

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

local function copy_box(box)
    if not box then return nil end
    return {x = box.x, y = box.y, w = box.w, h = box.h}
end

local function clamp_region(x, y, w, h)
    x = tonumber(x)
    y = tonumber(y)
    w = tonumber(w)
    h = tonumber(h)
    if not (x and y and w and h) then return nil end
    w = math.max(MIN_BOX, math.min(100, w))
    h = math.max(MIN_BOX, math.min(100, h))
    x = math.max(0, math.min(100 - w, x))
    y = math.max(0, math.min(100 - h, y))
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

local function box_pixels(box)
    local d = display_rect()
    if not d or not box then return nil end
    local x1 = d.left + (box.x / 100) * d.width
    local y1 = d.top + (box.y / 100) * d.height
    return {
        d = d,
        x1 = x1, y1 = y1,
        x2 = x1 + (box.w / 100) * d.width,
        y2 = y1 + (box.h / 100) * d.height,
    }
end

local function clamp_window_x(v, limit)
    if v < 0 then return 0 end
    if v > limit then return limit end
    return v
end

local function clamp_window_y(v, limit)
    if v < 0 then return 0 end
    if v > limit then return limit end
    return v
end

local function handle_points(p)
    local mx, my = (p.x1 + p.x2) / 2, (p.y1 + p.y2) / 2
    local points = {
        {name = "nw", x = p.x1, y = p.y1},
        {name = "n", x = mx, y = p.y1},
        {name = "ne", x = p.x2, y = p.y1},
        {name = "e", x = p.x2, y = my},
        {name = "se", x = p.x2, y = p.y2},
        {name = "s", x = mx, y = p.y2},
        {name = "sw", x = p.x1, y = p.y2},
        {name = "w", x = p.x1, y = my},
    }
    -- panscan can crop the video wider/taller than the window. Keep the
    -- handles of an off-screen edge reachable at the nearest window edge.
    for _, h in ipairs(points) do
        h.x = clamp_window_x(h.x, p.d.ow)
        h.y = clamp_window_y(h.y, p.d.oh)
    end
    return points
end

local function draw_region(box, with_handles)
    local p = box_pixels(box)
    if not p then return end
    local a = assdraw.ass_new()
    a:new_event()
    a:pos(0, 0)
    a:append("{\\bord2\\shad0\\3c&HD06F2F&\\3a&H00&\\1a&HFF&}")
    a:draw_start()
    a:rect_cw(p.x1, p.y1, p.x2, p.y2)
    a:draw_stop()
    if with_handles then
        local fs = math.max(8, math.floor(HANDLE_RADIUS * 2 + 2))
        for _, h in ipairs(handle_points(p)) do
            a:new_event()
            a:append("{\\an5\\fs" .. fs ..
                     "\\bord1\\shad0\\c&HFFFFFF&\\3c&HD06F2F&\\3a&H00&\\1a&H00&}")
            a:pos(h.x, h.y)
            a:append("●")
        end
    end
    mp.set_osd_ass(p.d.ow, p.d.oh, a.text)
end

local function draw_pending()
    if pending then
        draw_region(pending, true)
    end
end

local function draw_preview()
    if not first or not cursor then return end
    local x1, y1 = point_to_frac(first.x, first.y)
    local x2, y2 = point_to_frac(cursor.x, cursor.y)
    if not x1 or not x2 then return end
    local box = clamp_region(math.min(x1, x2) * 100, math.min(y1, y2) * 100,
                             math.abs(x2 - x1) * 100, math.abs(y2 - y1) * 100)
    if box then draw_region(box, false) end
end

local function clear_osd()
    mp.set_osd_ass(1280, 720, "")
end

local function hit_test(box, x, y)
    local p = box_pixels(box)
    if not p then return nil end
    for _, h in ipairs(handle_points(p)) do
        if math.abs(x - h.x) <= HANDLE_HIT_PX
                and math.abs(y - h.y) <= HANDLE_HIT_PX then
            return h.name
        end
    end
    local x1 = clamp_window_x(p.x1, p.d.ow)
    local x2 = clamp_window_x(p.x2, p.d.ow)
    local y1 = clamp_window_y(p.y1, p.d.oh)
    local y2 = clamp_window_y(p.y2, p.d.oh)
    if x >= x1 - EDGE_HIT_PX and x <= x2 + EDGE_HIT_PX
            and y >= y1 - EDGE_HIT_PX and y <= y2 + EDGE_HIT_PX then
        if math.abs(x - x1) <= EDGE_HIT_PX then return "w" end
        if math.abs(x - x2) <= EDGE_HIT_PX then return "e" end
        if math.abs(y - y1) <= EDGE_HIT_PX then return "n" end
        if math.abs(y - y2) <= EDGE_HIT_PX then return "s" end
        if x > p.x1 and x < p.x2 and y > p.y1 and y < p.y2 then
            return "move"
        end
    end
    return nil
end


local function set_region_cursor(token)
    if cursor_sent == token then return end
    cursor_sent = token
    mp.commandv("script-message", "vsa-region-cursor", token)
end

local function cursor_for_hit(hit)
    if hit == "move" then return "move" end
    if hit == "nw" or hit == "se" then return "nwse" end
    if hit == "ne" or hit == "sw" then return "nesw" end
    if hit == "n" or hit == "s" then return "ns" end
    if hit == "e" or hit == "w" then return "ew" end
    return "cross"
end

local function update_hover_cursor(x, y)
    if not selecting then return end
    local hit = nil
    if dragging then
        hit = dragging.mode
    elseif pending then
        hit = hit_test(pending, x, y)
    end
    set_region_cursor(cursor_for_hit(hit))
end

local function move_box(start_box, start_x, start_y, x, y)
    local d = display_rect()
    if not d then return start_box end
    local dx = (x - start_x) / d.width * 100
    local dy = (y - start_y) / d.height * 100
    return clamp_region(start_box.x + dx, start_box.y + dy,
                        start_box.w, start_box.h)
end

local function resize_box(start_box, handle, x, y)
    local fx, fy = point_to_frac(x, y)
    if not fx then return start_box end
    local px, py = fx * 100, fy * 100
    local x1, y1 = start_box.x, start_box.y
    local x2, y2 = x1 + start_box.w, y1 + start_box.h
    if handle:find("w") then
        x1 = math.min(px, x2 - MIN_BOX)
    end
    if handle:find("e") then
        x2 = math.max(px, x1 + MIN_BOX)
    end
    if handle:find("n") then
        y1 = math.min(py, y2 - MIN_BOX)
    end
    if handle:find("s") then
        y2 = math.max(py, y1 + MIN_BOX)
    end
    return clamp_region(x1, y1, x2 - x1, y2 - y1)
end

local function clear_selection()
    local was_selecting = selecting
    if was_selecting then set_region_cursor("default") end
    selecting = false
    pending = nil
    first = nil
    cursor = nil
    dragging = nil
    pointer_down = false
    press_start = nil
    press_moved = false
    press_second = false
    for _, key in ipairs({"ENTER", "KP_ENTER", "r", "ESC"}) do
        mp.remove_key_binding("vsa-ocr-region-" .. key)
    end
    mp.set_osd_ass(1280, 720, "")
    return was_selecting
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
    local was_selecting = clear_selection()
    restore_mask()
    if not was_selecting then return end
    mp.commandv("script-message", "vsa-ocr-region",
                string.format("%.2f", r.x), string.format("%.2f", r.y),
                string.format("%.2f", r.w), string.format("%.2f", r.h))
    dbg(string.format("commit x=%.2f y=%.2f w=%.2f h=%.2f",
                      r.x, r.y, r.w, r.h))
    mp.osd_message("硬字幕 OCR：开始识别", 1.2)
end

local function abort_selection(notify)
    local was_selecting = clear_selection()
    restore_mask()
    if notify and was_selecting then
        mp.commandv("script-message", "vsa-ocr-region-cancel")
    end
    if was_selecting then dbg("cancel") end
end

local function start_new_box(x, y)
    pending = nil
    dragging = nil
    first = {x = x, y = y}
    cursor = {x = x, y = y}
end

local function finish_new_box()
    if not first or not cursor then return false end
    local x1, y1 = point_to_frac(first.x, first.y)
    local x2, y2 = point_to_frac(cursor.x, cursor.y)
    if not x1 or not x2 then return false end
    local w, h = math.abs(x2 - x1) * 100, math.abs(y2 - y1) * 100
    if w < MIN_BOX or h < MIN_BOX then
        return false
    end
    pending = clamp_region(math.min(x1, x2) * 100, math.min(y1, y2) * 100, w, h)
    first = nil
    cursor = nil
    return pending ~= nil
end

local function on_pointer_press(x, y)
    if not selecting then return end
    local p = {x = x, y = y}
    pointer_down = true
    press_start = p
    press_moved = false
    press_second = false
    if pending then
        local hit = hit_test(pending, x, y)
        if hit then
            dragging = {mode = hit, box = copy_box(pending),
                        start_x = x, start_y = y}
            press_start = p
            update_hover_cursor(x, y)
            return
        end
        start_new_box(x, y)
        clear_osd()
        update_hover_cursor(x, y)
        return
    end
    if first then
        press_second = true
        cursor = p
        press_start = p
        update_hover_cursor(x, y)
        return
    end
    start_new_box(x, y)
    clear_osd()
    update_hover_cursor(x, y)
end
local function on_pointer_move(x, y)
    if not selecting then return end
    local p = {x = x, y = y}
    if dragging then
        if dragging.mode == "move" then
            pending = move_box(dragging.box, dragging.start_x, dragging.start_y,
                               x, y)
        else
            pending = resize_box(dragging.box, dragging.mode, x, y)
        end
        draw_pending()
        update_hover_cursor(x, y)
        return
    end
    if first then
        cursor = p
        if pointer_down and press_start then
            local dx, dy = x - press_start.x, y - press_start.y
            if dx * dx + dy * dy > DRAG_START_PX * DRAG_START_PX then
                press_moved = true
            end
        end
        draw_preview()
    end
    update_hover_cursor(x, y)
end
local function on_pointer_release(x, y)
    if not selecting then return end
    if dragging then
        if dragging.mode == "move" then
            pending = move_box(dragging.box, dragging.start_x, dragging.start_y,
                               x, y)
        else
            pending = resize_box(dragging.box, dragging.mode, x, y)
        end
        dragging = nil
        pointer_down = false
        draw_pending()
        update_hover_cursor(x, y)
        return
    end
    if first then
        cursor = {x = x, y = y}
        if press_second or press_moved then
            if finish_new_box() then
                draw_pending()
                mp.osd_message("Enter 开始 OCR；Esc 取消；可拖边/角缩放", 2.5)
            else
                first = nil
                cursor = nil
                clear_osd()
                mp.osd_message("框选区域太小，请重新框选", 2)
            end
        end
    end
    pointer_down = false
    press_second = false
    press_moved = false
    press_start = nil
    update_hover_cursor(x, y)
end
local function on_enter()
    if not selecting then return end
    if dragging then
        dragging = nil
        pointer_down = false
    end
    if pending then
        finish_selection()
    else
        mp.osd_message("请先点击画面框选 OCR 区域", 2)
    end
end

local function on_reset()
    if not selecting then return end
    pending = nil
    first = nil
    cursor = nil
    dragging = nil
    pointer_down = false
    press_start = nil
    press_moved = false
    press_second = false
    clear_osd()
    mp.osd_message("请点击画面起点，再点击终点；Esc 取消", 2.5)
    set_region_cursor("cross")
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
    pending = clamp_region(x, y, w, h)
    first = nil
    cursor = nil
    dragging = nil
    pointer_down = false
    press_start = nil
    press_moved = false
    press_second = false
    last_escape_at = 0
    mp.add_forced_key_binding("ENTER", "vsa-ocr-region-ENTER", on_enter)
    mp.add_forced_key_binding("KP_ENTER", "vsa-ocr-region-KP_ENTER", on_enter)
    mp.add_forced_key_binding("r", "vsa-ocr-region-r", on_reset)
    mp.add_forced_key_binding("ESC", "vsa-ocr-region-ESC", on_escape)
    set_region_cursor("cross")
    if pending then
        draw_pending()
        mp.osd_message("拖边/角缩放，框内拖动；Enter 开始 OCR，Esc 取消", 4)
        dbg(string.format("start with initial x=%.2f y=%.2f w=%.2f h=%.2f",
                          pending.x, pending.y, pending.w, pending.h))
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

mp.register_script_message("vsa-ocr-pointer", function(action, x, y)
    local px, py = tonumber(x), tonumber(y)
    if not px or not py then return end
    if action == "press" then
        on_pointer_press(px, py)
    elseif action == "move" then
        on_pointer_move(px, py)
    elseif action == "release" then
        on_pointer_release(px, py)
    end
end)

mp.register_event("end-file", function()
    if selecting then abort_selection(true) end
end)

-- 框选期间拖动进度条 seek 后重画选区框，避免 seek 后 OSD 框消失，
-- 便于按 Enter 前在不同时间点确认硬字幕是否都在选区内。
mp.register_event("seek", function()
    if selecting and pending then draw_pending() end
end)
