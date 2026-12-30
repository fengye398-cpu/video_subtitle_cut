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
    local path = home .. "/.video_subtitle_app/subtitle_mask_state.json"
    local f = io.open(path, "w")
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

local function safe_blur_radii(value, vw, vh, crop_w, crop_h)
    local b = effective_blur(value)
    if not (vw and vh and vw > 0 and vh > 0) then return b, b end
    -- Leave one pixel of rounding margin; crop dimensions are rounded by
    -- libavfilter, and assume 4:2:0 so the chroma cap is also safe for
    -- 4:2:2 / 4:4:4 inputs.
    local pw = math.max(0, math.floor(vw * crop_w) - 1)
    local ph = math.max(0, math.floor(vh * crop_h) - 1)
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
    if not mp.get_property_native("video-out-params") then return false end
    local x, y = cfg.x / 100, cfg.y / 100
    local w, h = cfg.w / 100, cfg.h / 100
    local b = effective_blur(cfg.blur)

    -- selection-blur.lua crops ceil(radius/2) extra pixels on the right and
    -- bottom so boxblur has surrounding pixels at the mask edge.  Clamp those
    -- margins to the frame: the app commonly masks the full width/bottom,
    -- where an unclamped overscan would make crop fail.
    local pad = math.ceil(b / 2)
    local vw = mp.get_property_number("video-params/w")
        or mp.get_property_number("video-out-params/dw")
    local vh = mp.get_property_number("video-params/h")
        or mp.get_property_number("video-out-params/dh")
    local crop_w = w
    local crop_h = h
    if vw and vw > 0 then
        crop_w = math.min(1 - x, w + pad / vw)
    end
    if vh and vh > 0 then
        crop_h = math.min(1 - y, h + pad / vh)
    end
    local prefix = string.format(
        "split=2[base][fg];[fg]crop=iw*%.6f:ih*%.6f:iw*%.6f:ih*%.6f,",
        crop_w, crop_h, x, y)
    local suffix = string.format(
        ";[base][blur]overlay=W*%.6f:H*%.6f", x, y)
    local luma_b, chroma_b = safe_blur_radii(cfg.blur, vw, vh, crop_w, crop_h)
    if luma_b < b or chroma_b < b then
        dbg(string.format(
            "mask blur clamped requested=%d luma=%d chroma=%d crop_px=%.1fx%.1f",
            b, luma_b, chroma_b, (vw or 0) * crop_w, (vh or 0) * crop_h))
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
            "split=2[base][fg];[fg]crop=iw*%.6f:ih*%.6f:iw*%.6f:ih*%.6f," ..
            "drawbox=x=0:y=0:w=iw:h=ih:color=%s@1:t=fill," ..
            "noise=alls=6:allf=p[panel];[base][panel]overlay=W*%.6f:H*%.6f",
            w, h, x, y, color, x, y)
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
            add_filter()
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


-- ---------- selection mode ----------
local selecting = false
local first = nil
local cursor = nil
local assdraw = require 'mp.assdraw'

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
    -- 靠近视频画面边缘时自动吸附，方便铺满宽度/底部。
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

local function draw_selection()
    if not first or not cursor then return end
    local d = display_rect()
    if not d then return end
    local x1, y1 = point_to_frac(first.x, first.y)
    local x2, y2 = point_to_frac(cursor.x, cursor.y)
    if not x1 or not x2 then return end
    local px1, py1 = d.left + x1 * d.width, d.top + y1 * d.height
    local px2, py2 = d.left + x2 * d.width, d.top + y2 * d.height
    local a = assdraw.ass_new()
    a:new_event()
    a:pos(0, 0)
    a:append("{\\bord2\\shad0\\3c&HD06F2F&\\3a&H00&\\1a&HFF&}")
    a:draw_start()
    a:rect_cw(math.min(px1, px2), math.min(py1, py2),
              math.max(px1, px2), math.max(py1, py2))
    a:draw_stop()
    mp.set_osd_ass(d.ow, d.oh, a.text)
end

local function clear_selection()
    selecting = false
    first = nil
    cursor = nil
    for _, key in ipairs({"MOUSE_MOVE", "MOUSE_BTN0", "ENTER", "ESC"}) do
        mp.remove_key_binding("vsa-mask-select-" .. key)
    end
    mp.set_osd_ass(1280, 720, "")
end

local function reset_first_point()
    first = nil
    cursor = nil
    mp.set_osd_ass(1280, 720, "")
    mp.osd_message("已取消起点，请重新点击起点；再按 Esc 退出框选", 2.5)
    dbg("select reset first point")
    mp.commandv("script-message", "vsa-subtitle-mask-select-reset")
end

local function abort_selection()
    clear_selection()
    dbg("select abort")
    mp.commandv("script-message", "vsa-subtitle-mask-select-cancel")
end

local last_escape_at = 0

local function on_escape()
    if not selecting then return end
    local now = os.clock()
    if now - last_escape_at < 0.6 then
        dbg(string.format("select ignore repeated Esc dt=%.3fs", now - last_escape_at))
        return
    end
    last_escape_at = now
    if first then
        reset_first_point()
    else
        abort_selection()
    end
end

local function finish_selection()
    if not first or not cursor then return end
    local x1, y1 = point_to_frac(first.x, first.y)
    local x2, y2 = point_to_frac(cursor.x, cursor.y)
    if not x1 or not x2 then abort_selection(); return end
    local x, y = math.min(x1, x2), math.min(y1, y2)
    local w, h = math.abs(x2 - x1), math.abs(y2 - y1)
    if w < 0.02 or h < 0.02 then
        mp.osd_message("框选区域太小，请重新框选", 2)
        first = nil
        return
    end
    cfg.x, cfg.y, cfg.w, cfg.h = x * 100, y * 100, w * 100, h * 100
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
    dbg(string.format("select commit x=%.2f y=%.2f w=%.2f h=%.2f", cfg.x, cfg.y, cfg.w, cfg.h))
    mp.commandv("script-message", "vsa-subtitle-mask-select-done")
    mp.osd_message("已应用模糊遮挡", 1.2)
end

local function on_move()
    if not selecting then return end
    local x, y = mp.get_mouse_pos()
    cursor = {x = x, y = y}
    draw_selection()
end

local function on_click()
    if not selecting then return end
    local x, y = mp.get_mouse_pos()
    if not first then
        first = {x = x, y = y}
        cursor = {x = x, y = y}
        dbg(string.format("select first point x=%d y=%d", x, y))
        mp.osd_message("再点击一次确定框选区域，Esc 取消起点", 2)
    else
        cursor = {x = x, y = y}
        finish_selection()
    end
end

local function start_selection()
    remove_filter()
    enabled = false
    save_state()
    notify()
    selecting = true
    first = nil
    cursor = nil
    last_escape_at = 0
    mp.add_forced_key_binding("MOUSE_MOVE", "vsa-mask-select-MOUSE_MOVE", on_move)
    mp.add_forced_key_binding("MOUSE_BTN0", "vsa-mask-select-MOUSE_BTN0", on_click)
    mp.add_forced_key_binding("ENTER", "vsa-mask-select-ENTER", on_click)
    mp.add_forced_key_binding("ESC", "vsa-mask-select-ESC", on_escape)
    dbg("select start")
    mp.commandv("script-message", "vsa-subtitle-mask-select-start")
    mp.osd_message("在画面上点击起点，移动鼠标，再点击终点；Esc 取消起点", 3)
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
    if changed and existing then
        enabled = want
        apply()
        save_state()
        notify()
        if enabled then
            mp.osd_message("遮挡硬字幕：开", 1)
        else
            mp.osd_message("遮挡硬字幕：关", 1)
        end
    else
        set_enabled(want)
    end
end)

mp.register_script_message("vsa-subtitle-mask-select", start_selection)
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
    local f = find_filter()
    if f and f.enabled then return end
    if f then
        mp.commandv("vf", "toggle", "@vsa-mask")
    else
        add_filter()
    end
end)
