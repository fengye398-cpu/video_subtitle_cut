-- SubtitleLearn: blur a user-selected video region to cover burned-in subtitles.
-- Blur is a video filter, so ASS subtitles stay above the blurred area.

local cfg = {x = 0, y = 72, w = 100, h = 24, blur = 20, style = "blur", color = "0x2B2D31"}
local enabled = false
local filter_exists = false
local filter_active = false

local function dbg(msg)
    local home = os.getenv("USERPROFILE") or ""
    if home == "" then return end
    local f = io.open(home .. "/.video_subtitle_app/logs/subtitle_mask_debug.log", "a")
    if not f then return end
    f:write(string.format("%s %s\n", os.date("%H:%M:%S"), msg))
    f:close()
end

local latency_at = nil
local latency_want = nil

local function arm_latency(on)
    latency_at = os.clock()
    latency_want = not not on
end

local function save_state()
    local home = os.getenv("USERPROFILE") or ""
    if home == "" then return end
    local path = home .. "/.video_subtitle_app/settings/subtitle_mask_state.json"
    local f = io.open(path, "w")
    if not f then
        -- settings/ 目录还没建好时回退到旧位置，避免状态保存失败
        path = home .. "/.video_subtitle_app/subtitle_mask_state.json"
        f = io.open(path, "w")
    end
    if not f then return end
    f:write(string.format(
        '{"enabled":%s,"x":%.2f,"y":%.2f,"w":%.2f,"h":%.2f,"blur":%d,"style":"%s","color":"%s"}',
        enabled and "true" or "false", cfg.x, cfg.y, cfg.w, cfg.h,
        math.floor(cfg.blur), cfg.style, cfg.color))
    f:close()
end

local function num(v, lo, hi, fallback)
    local n = tonumber(v)
    if not n then n = fallback end
    if n < lo then n = lo end
    if n > hi then n = hi end
    return n
end

-- selection-blur.lua uses boxblur=luma_radius capped at 25.  The app's
-- 1..20 control is kept for backwards compatibility, but 20 now maps to
-- the same effective 25px radius instead of stopping at 20.
local function effective_blur(value)
    local n = num(value, 1, 20, 20)
    return math.max(1, math.min(25, math.floor(n * 1.25 + 0.5)))
end

-- boxblur requires each plane's radius to fit inside that plane.  For
-- 4:2:0 the chroma plane is half the crop size; a 74px-tall mask therefore
-- only allows chroma radius 18 (UI 14).  At UI 15 the requested radius is 19,
-- libavfilter rejects it asynchronously and MPV disables the whole filter.
local function radius_cap(px)
    if not px or px <= 1 then return 0 end
    return math.floor((px - 1) / 2)
end

local function safe_blur_radii(value, crop_w_px, crop_h_px)
    local b = effective_blur(value)
    if not (crop_w_px and crop_h_px and crop_w_px > 0 and crop_h_px > 0) then
        return b, b
    end
    -- Leave one pixel of rounding margin, and assume 4:2:0 so the chroma
    -- cap is also safe for 4:2:2 / 4:4:4 inputs.
    local pw = math.max(0, math.floor(crop_w_px) - 1)
    local ph = math.max(0, math.floor(crop_h_px) - 1)
    local luma = math.min(b, radius_cap(pw), radius_cap(ph))
    local cw = math.ceil(pw / 2)
    local ch = math.ceil(ph / 2)
    local chroma = math.min(b, radius_cap(cw), radius_cap(ch))
    return luma, chroma
end

local function norm_color(value)
    local s = tostring(value or ""):lower():gsub("^#", ""):gsub("^0x", "")
    if not s:match("^%x%x%x%x%x%x$") then return "0x2B2D31" end
    return "0x" .. s
end

local function find_filter()
    local vf = mp.get_property_native("vf")
    if type(vf) ~= "table" then return nil end
    for _, f in ipairs(vf) do
        if f.label == "vsa-mask" then return f end
    end
    return nil
end

local function remove_filter()
    local vf = mp.get_property_native("vf")
    if type(vf) ~= "table" then return end
    for _, f in ipairs(vf) do
        if f.label == "vsa-mask" then
            mp.commandv("vf", "remove", "@vsa-mask")
            filter_exists = false
            filter_active = false
            return
        end
    end
end

local function add_filter()
    remove_filter()
    if not mp.get_property_native("video-out-params") then
        dbg("mask filter deferred: video-out-params not ready")
        return false
    end
    local x, y = cfg.x / 100, cfg.y / 100
    local w, h = cfg.w / 100, cfg.h / 100
    local b = effective_blur(cfg.blur)

    -- selection-blur.lua crops ceil(radius/2) extra pixels on the right and
    -- bottom so boxblur has surrounding pixels at the mask edge.  Clamp those
    -- margins to the frame: the app commonly masks the full width/bottom,
    -- where an unclamped overscan would make crop fail.
    --
    -- Align the region outward to even pixels.  A fractional 76%+24% mask
    -- otherwise rounds the crop two source rows short on low-resolution video
    -- and leaves a visible strip above the bottom edge.
    local pad = math.ceil(b / 2)
    local vw = mp.get_property_number("video-params/w")
        or mp.get_property_number("video-out-params/dw")
    local vh = mp.get_property_number("video-params/h")
        or mp.get_property_number("video-out-params/dh")
    local left = string.format("floor(iw*%.6f/2)*2", x)
    local top = string.format("floor(ih*%.6f/2)*2", y)
    local right = string.format("min(iw,ceil(iw*%.6f/2)*2)", x + w)
    local bottom = string.format("min(ih,ceil(ih*%.6f/2)*2)", y + h)
    local overlay_x = string.format("floor(W*%.6f/2)*2", x)
    local overlay_y = string.format("floor(H*%.6f/2)*2", y)
    local pad_even = math.ceil(pad / 2) * 2
    local crop_w_expr = string.format(
        "min(iw-(%s),(%s)-(%s)+%d)", left, right, left, pad_even)
    local crop_h_expr = string.format(
        "min(ih-(%s),(%s)-(%s)+%d)", top, bottom, top, pad_even)
    local prefix = string.format(
        "split=2[base][fg];[fg]crop='%s':'%s':'%s':'%s',",
        crop_w_expr, crop_h_expr, left, top)
    local suffix = string.format(
        ";[base][blur]overlay='%s':'%s'", overlay_x, overlay_y)
    local crop_w_px = nil
    local crop_h_px = nil
    if vw and vh and vw > 0 and vh > 0 then
        local x0 = math.floor(vw * x / 2) * 2
        local y0 = math.floor(vh * y / 2) * 2
        local x1 = math.min(vw, math.ceil(vw * (x + w) / 2) * 2)
        local y1 = math.min(vh, math.ceil(vh * (y + h) / 2) * 2)
        crop_w_px = math.min(vw - x0, (x1 - x0) + pad_even)
        crop_h_px = math.min(vh - y0, (y1 - y0) + pad_even)
    end
    local luma_b, chroma_b = safe_blur_radii(cfg.blur, crop_w_px, crop_h_px)
    if luma_b < b or chroma_b < b then
        dbg(string.format(
            "mask blur clamped requested=%d luma=%d chroma=%d crop_px=%sx%s",
            b, luma_b, chroma_b, tostring(crop_w_px), tostring(crop_h_px)))
    end

    local function blur_graph(lr, cr)
        local lp = lr > 0 and 2 or 0
        local cp = cr > 0 and 2 or 0
        return string.format("boxblur=%d:%d:%d:%d:0:0[blur]", lr, lp, cr, cp)
    end

    local function graph_for(kind)
        if kind == "boxblur-safe" then
            return prefix .. blur_graph(luma_b, 0) .. suffix
        end
        -- Same luma+chroma boxblur as selection-blur.lua, but with the chroma
        -- radius capped to what the cropped chroma plane can accept.
        return prefix .. blur_graph(luma_b, chroma_b) .. suffix
    end

    if cfg.style == "frost" then
        local color = norm_color(cfg.color)
        local graph = string.format(
            "split=2[base][fg];[fg]crop='(%s)-(%s)':'(%s)-(%s)':'%s':'%s'," ..
            "drawbox=x=0:y=0:w=iw:h=ih:color=%s@1:t=fill," ..
            "noise=alls=6:allf=p[panel];[base][panel]overlay='%s':'%s'",
            right, left, bottom, top, left, top, color, overlay_x, overlay_y)
        local ok = mp.commandv("vf", "add", "@vsa-mask:lavfi=[" .. graph .. "]")
        if ok then
            filter_exists = true
            filter_active = true
            dbg("mask filter applied frost")
            return true
        end
        dbg("mask filter failed frost")
    else
        -- Prefer the full boxblur (luma + chroma), matching selection-blur.lua.
        -- Keep the luma-only fallback for older mpv/libavfilter builds that
        -- reject large chroma radii. gblur has crashed some mpv builds and
        -- remains unused.
        local order = {"boxblur", "boxblur-safe"}
        for _, kind in ipairs(order) do
            remove_filter()
            local graph = graph_for(kind)
            local ok = mp.commandv("vf", "add", "@vsa-mask:lavfi=[" .. graph .. "]")
            if ok then
                filter_exists = true
                filter_active = true
                dbg(string.format("mask filter applied %s blur=%d luma=%d chroma=%d",
                                  kind, b, luma_b, chroma_b))
                return true
            end
            dbg(string.format("mask filter failed %s blur=%d luma=%d chroma=%d",
                              kind, b, luma_b, chroma_b))
        end
    end

    enabled = false
    save_state()
    mp.commandv("script-message", "vsa-subtitle-mask-off")
    mp.osd_message("遮挡滤镜应用失败", 2)
    return false
end

local function apply()
    remove_filter()
    if not enabled then return end
    add_filter()
end

local function notify()
    mp.commandv("script-message", enabled and "vsa-subtitle-mask-on"
                                        or "vsa-subtitle-mask-off")
end

local pending_timer = nil
local pending_on = nil

-- 滤镜丢失兜底：切换视频后 video-out-params 往往还没就绪，第一次 add_filter
-- 会静默失败；这里短暂定时重试直到新视频的滤镜真正启用，避免“状态是开、
-- 画面却没遮挡”只能靠切换遮挡方式恢复。
local ensure_timer = nil
local ensure_tries = 0
local ensure_filter_soon

ensure_filter_soon = function(delay)
    if ensure_timer then return end
    ensure_timer = mp.add_timeout(delay or 0.1, function()
        ensure_timer = nil
        if not enabled then
            ensure_tries = 0
            return
        end
        local f = find_filter()
        if f and f.enabled then
            ensure_tries = 0
            return
        end
        ensure_tries = ensure_tries + 1
        if ensure_tries > 25 then
            dbg("mask ensure gave up")
            ensure_tries = 0
            return
        end
        if f then
            mp.commandv("vf", "toggle", "@vsa-mask")
            ensure_filter_soon(0.1)
        elseif add_filter() then
            ensure_tries = 0
        elseif enabled then
            ensure_filter_soon(0.1)
        end
    end)
end

local function commit_toggle()
    local on = pending_on
    pending_on = nil
    pending_timer = nil
    if on == nil then return end
    local f = find_filter()
    arm_latency(on)
    dbg(string.format("toggle request on=%s existing=%s active=%s", tostring(on),
                      tostring(f ~= nil), tostring(f and f.enabled or false)))
    if on then
        if not f then
            if not add_filter() and enabled then
                ensure_tries = 0
                ensure_filter_soon(0.1)
            end
        elseif not f.enabled then
            mp.commandv("vf", "toggle", "@vsa-mask")
        end
    elseif f and f.enabled then
        mp.commandv("vf", "toggle", "@vsa-mask")
    end
end

local function set_enabled(on)
    enabled = not not on
    pending_on = enabled
    save_state()
    notify()
    if pending_timer then pending_timer:kill() end
    pending_timer = mp.add_timeout(0.08, commit_toggle)
    if enabled then
        mp.osd_message("遮挡硬字幕：开", 1)
    else
        mp.osd_message("遮挡硬字幕：关", 1)
    end
end


-- ---------- selection/edit mode ----------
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
local assdraw = require 'mp.assdraw'
local last_escape_at = 0

local MIN_BOX = 2.0
local HANDLE_HIT_PX = 9
local EDGE_HIT_PX = 6
local DRAG_START_PX = 4
local HANDLE_RADIUS = 7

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
    -- panscan=1 时视频画面会比窗口大，完整的视频左右边缘在窗口外，
    -- 无法用鼠标点到。此时靠近窗口边缘也应吸附到视频的 0%/100%，
    -- 这样拖到播放器左右/底部边缘就能铺满整条底部遮挡。
    local win_w, win_h = mp.get_osd_size()
    if win_w and win_w > 0 then
        if x <= EDGE_SNAP_PX then
            fx = 0
        elseif x >= win_w - EDGE_SNAP_PX then
            fx = 1
        end
    end
    if win_h and win_h > 0 then
        if y <= EDGE_SNAP_PX then
            fy = 0
        elseif y >= win_h - EDGE_SNAP_PX then
            fy = 1
        end
    end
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
    for _, key in ipairs({"ENTER", "ESC"}) do
        mp.remove_key_binding("vsa-mask-select-" .. key)
    end
    mp.set_osd_ass(1280, 720, "")
    return was_selecting
end

local function reset_first_point()
    first = nil
    cursor = nil
    dragging = nil
    pointer_down = false
    press_start = nil
    press_moved = false
    press_second = false
    draw_pending()
    if not pending then clear_osd() end
    mp.osd_message("已取消起点，请重新点击起点；再按 Esc 退出框选", 2.5)
    dbg("select reset first point")
    mp.commandv("script-message", "vsa-subtitle-mask-select-reset")
    set_region_cursor("cross")
end

local function abort_selection()
    local was_selecting = clear_selection()
    dbg("select abort")
    if was_selecting then
        mp.commandv("script-message", "vsa-subtitle-mask-select-cancel")
    end
end

local function finish_selection()
    if not pending then
        mp.osd_message("请先框选遮挡区域", 2)
        return
    end
    local r = clamp_region(pending.x, pending.y, pending.w, pending.h)
    if not r then
        mp.osd_message("遮挡区域无效，请重新框选", 2)
        return
    end
    cfg.x, cfg.y, cfg.w, cfg.h = r.x, r.y, r.w, r.h
    enabled = true
    filter_exists = false
    filter_active = false
    save_state()
    mp.commandv("script-message", "vsa-subtitle-mask-region",
                string.format("%.2f", cfg.x), string.format("%.2f", cfg.y),
                string.format("%.2f", cfg.w), string.format("%.2f", cfg.h))
    clear_selection()
    enabled = true
    apply()
    notify()
    dbg(string.format("select commit x=%.2f y=%.2f w=%.2f h=%.2f",
                      cfg.x, cfg.y, cfg.w, cfg.h))
    mp.commandv("script-message", "vsa-subtitle-mask-select-done")
    mp.osd_message("已应用模糊遮挡", 1.2)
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
                mp.osd_message("Enter 应用；Esc 取消；可拖边/角缩放", 2.5)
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
    elseif first and cursor then
        if finish_new_box() then
            finish_selection()
        else
            mp.osd_message("请先框选一个足够的区域", 2)
        end
    else
        mp.osd_message("请先点击画面框选遮挡区域", 2)
    end
end

local function start_selection(x, y, w, h)
    if selecting then abort_selection() end
    remove_filter()
    enabled = false
    save_state()
    notify()
    selecting = true
    local box = nil
    if x ~= nil then
        box = clamp_region(x, y, w, h)
    end
    if not box then
        box = clamp_region(cfg.x, cfg.y, cfg.w, cfg.h)
    end
    pending = box
    first = nil
    cursor = nil
    dragging = nil
    pointer_down = false
    press_start = nil
    press_moved = false
    press_second = false
    last_escape_at = 0
    mp.add_forced_key_binding("ENTER", "vsa-mask-select-ENTER", on_enter)
    mp.add_forced_key_binding("ESC", "vsa-mask-select-ESC", on_escape)
    set_region_cursor("cross")
    dbg("select start")
    mp.commandv("script-message", "vsa-subtitle-mask-select-start")
    if pending then
        draw_pending()
        mp.osd_message("拖边/角缩放，框内拖动；Enter 应用，Esc 取消", 4)
    else
        clear_osd()
        mp.osd_message("在画面上点击起点，再点击终点；Esc 取消", 3)
    end
end

mp.register_script_message("vsa-subtitle-mask-set", function(on, x, y, w, h, blur, style, color)
    if selecting then abort_selection() end
    local old = {cfg.x, cfg.y, cfg.w, cfg.h, cfg.blur, cfg.style, cfg.color}
    cfg.x = num(x, 0, 95, cfg.x)
    cfg.y = num(y, 0, 95, cfg.y)
    cfg.w = num(w, 1, 100 - cfg.x, cfg.w)
    cfg.h = num(h, 1, 100 - cfg.y, cfg.h)
    cfg.blur = num(blur, 1, 20, cfg.blur)
    cfg.style = (style == "blur") and "blur" or "frost"
    cfg.color = norm_color(color)
    local changed = old[1] ~= cfg.x or old[2] ~= cfg.y
        or old[3] ~= cfg.w or old[4] ~= cfg.h or old[5] ~= cfg.blur
        or old[6] ~= cfg.style or old[7] ~= cfg.color
    local want = on == "1" or on == 1 or on == true
    local existing = find_filter()
    if existing then
        -- 明确按目标状态重建滤镜：切换视频后旧滤镜可能被 mpv 禁用或失效，
        -- 只 toggle 或什么都不做会出现界面提示“开”但画面没有遮挡。
        enabled = want
        apply()
        save_state()
        notify()
        if enabled then
            local f = find_filter()
            if not (f and f.enabled) then
                ensure_tries = 0
                ensure_filter_soon(0.1)
            end
            mp.osd_message("遮挡硬字幕：开", 1)
        else
            mp.osd_message("遮挡硬字幕：关", 1)
        end
    else
        set_enabled(want)
    end
end)

mp.register_script_message("vsa-subtitle-mask-select", function(x, y, w, h)
    start_selection(x, y, w, h)
end)

mp.register_script_message("vsa-mask-pointer", function(action, x, y)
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
mp.register_script_message("vsa-subtitle-mask-toggle", function()
    if selecting then
        abort_selection()
        enabled = false
        save_state()
        notify()
        mp.osd_message("遮挡硬字幕：关", 1)
        return
    end
    set_enabled(not enabled)
end)

mp.observe_property("vf", "native", function(_, list)
    if latency_want == nil or not list then return end
    for _, f in ipairs(list) do
        if f.label == "vsa-mask" and f.enabled == latency_want then
            dbg(string.format("vf applied enabled=%s latency=%.1fms",
                              tostring(latency_want), (os.clock() - latency_at) * 1000))
            latency_want = nil
            latency_at = nil
            return
        end
    end
end)

mp.register_event("file-loaded", function()
    if not enabled then return end
    -- 切换视频后旧的 lavfi 滤镜可能已失效/被 mpv 禁用（分辨率或像素格式变化），
    -- 强制按新视频重建；若此时 video-out-params 未就绪则稍后重试。
    remove_filter()
    ensure_tries = 0
    if not add_filter() then
        if enabled then ensure_filter_soon(0.08) end
    end
end)

-- 进入 OCR 框选等场景时由编辑器调用：只结束遮挡框选并清掉 OSD 框，
-- 不改变遮挡开关状态，避免两个选区框叠加、指针只给其中一个导致另一个卡住。
mp.register_script_message("vsa-subtitle-mask-select-cancel", function()
    if selecting then abort_selection() end
end)

-- 框选期间拖动进度条 seek 后重画遮挡框，避免 seek 后 OSD 框消失。
mp.register_event("seek", function()
    if selecting and pending then draw_pending() end
end)
