#pragma once

#if defined(VK_USE_PLATFORM_WIN32_KHR) || defined(VK_USE_PLATFORM_XLIB_KHR)
#define RIKO_DXGI_WSI
#endif

namespace {
struct NativeWindow {
#if defined(VK_USE_PLATFORM_WIN32_KHR)
    static constexpr auto surface_extension = VK_KHR_WIN32_SURFACE_EXTENSION_NAME;
    HWND handle{};
    ~NativeWindow() { if (handle) DestroyWindow(handle); }
    bool open(uint32_t width, uint32_t height) {
        constexpr DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU;
        RECT bounds{0, 0, static_cast<LONG>(width), static_cast<LONG>(height)};
        if (!AdjustWindowRect(&bounds, style, FALSE)) return false;
        handle = CreateWindowExW(0, L"STATIC", L"RikoOS DXGI", style | WS_VISIBLE,
                                 CW_USEDEFAULT, CW_USEDEFAULT, bounds.right - bounds.left,
                                 bounds.bottom - bounds.top, nullptr, nullptr, GetModuleHandleW(nullptr), nullptr);
        return handle != nullptr;
    }
    VkResult surface(VkInstance instance, VkSurfaceKHR* out) const {
        const VkWin32SurfaceCreateInfoKHR info{VK_STRUCTURE_TYPE_WIN32_SURFACE_CREATE_INFO_KHR,
                                               nullptr, 0, GetModuleHandleW(nullptr), handle};
        return vkCreateWin32SurfaceKHR(instance, &info, nullptr, out);
    }
    bool open_for_present() const {
        MSG message{};
        while (IsWindow(handle) && PeekMessageW(&message, handle, 0, 0, PM_REMOVE))
            DispatchMessageW(&message);
        return IsWindow(handle);
    }
#elif defined(VK_USE_PLATFORM_XLIB_KHR)
    static constexpr auto surface_extension = VK_KHR_XLIB_SURFACE_EXTENSION_NAME;
    Display* display{};
    Window handle{};
    Atom close_request{};
    ~NativeWindow() {
        if (handle) XDestroyWindow(display, handle);
        if (display) XCloseDisplay(display);
    }
    bool open(uint32_t width, uint32_t height) {
        display = XOpenDisplay(nullptr);
        if (!display) return false;
        handle = XCreateSimpleWindow(display, DefaultRootWindow(display), 0, 0, width, height, 0, 0, 0);
        if (!handle) return false;
        close_request = XInternAtom(display, "WM_DELETE_WINDOW", False);
        XSetWMProtocols(display, handle, &close_request, 1);
        XStoreName(display, handle, "RikoOS DXGI");
        XMapWindow(display, handle);
        XSync(display, False);
        return true;
    }
    VkResult surface(VkInstance instance, VkSurfaceKHR* out) const {
        const VkXlibSurfaceCreateInfoKHR info{VK_STRUCTURE_TYPE_XLIB_SURFACE_CREATE_INFO_KHR,
                                              nullptr, 0, display, handle};
        return vkCreateXlibSurfaceKHR(instance, &info, nullptr, out);
    }
    bool open_for_present() const {
        while (XPending(display)) {
            XEvent event{};
            XNextEvent(display, &event);
            if (event.type == ClientMessage && static_cast<Atom>(event.xclient.data.l[0]) == close_request)
                return false;
        }
        return true;
    }
#else
    bool open(uint32_t, uint32_t) { return false; }
    VkResult surface(VkInstance, VkSurfaceKHR*) const { return VK_ERROR_EXTENSION_NOT_PRESENT; }
    bool open_for_present() const { return false; }
#endif
};
}
