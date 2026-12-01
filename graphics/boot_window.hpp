#pragma once

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#define VK_USE_PLATFORM_WIN32_KHR
#elif defined(RIKO_XLIB_WSI)
#define VK_USE_PLATFORM_XLIB_KHR
#include <X11/Xlib.h>
#endif

#include <vulkan/vulkan.h>
#include <stdexcept>

class BootWindow {
#ifdef _WIN32
    HWND window{};
#elif defined(RIKO_XLIB_WSI)
    Display* display{};
    Window window{};
    Atom closeRequest{};
#endif
public:
    static const char* extension() {
#ifdef _WIN32
        return VK_KHR_WIN32_SURFACE_EXTENSION_NAME;
#elif defined(RIKO_XLIB_WSI)
        return VK_KHR_XLIB_SURFACE_EXTENSION_NAME;
#else
        throw std::runtime_error("This build has no native window-system integration");
#endif
    }

    BootWindow(uint32_t width, uint32_t height) {
#ifdef _WIN32
        constexpr DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU;
        RECT size{0, 0, static_cast<LONG>(width), static_cast<LONG>(height)};
        if (!AdjustWindowRect(&size, style, FALSE))
            throw std::runtime_error("Cannot calculate the Vulkan probe window size");
        window = CreateWindowExW(0, L"STATIC", L"RikoOS Vulkan boot probe", style,
                                 CW_USEDEFAULT, CW_USEDEFAULT, size.right - size.left, size.bottom - size.top,
                                 nullptr, nullptr, GetModuleHandleW(nullptr), nullptr);
        if (!window) throw std::runtime_error("Cannot create a Win32 Vulkan probe window");
        ShowWindow(window, SW_SHOW);
#elif defined(RIKO_XLIB_WSI)
        display = XOpenDisplay(nullptr);
        if (!display) throw std::runtime_error("Cannot open the X11 display for Vulkan presentation");
        window = XCreateSimpleWindow(display, DefaultRootWindow(display), 0, 0, width, height, 0, 0, 0);
        if (!window) {
            XCloseDisplay(display);
            throw std::runtime_error("Cannot create an X11 Vulkan probe window");
        }
        XStoreName(display, window, "RikoOS Vulkan boot probe");
        closeRequest = XInternAtom(display, "WM_DELETE_WINDOW", False);
        XSetWMProtocols(display, window, &closeRequest, 1);
        XMapWindow(display, window);
        XSync(display, False);
#else
        (void)width;
        (void)height;
        extension();
#endif
    }

    BootWindow(const BootWindow&) = delete;
    BootWindow& operator=(const BootWindow&) = delete;

    ~BootWindow() {
#ifdef _WIN32
        if (IsWindow(window)) DestroyWindow(window);
#elif defined(RIKO_XLIB_WSI)
        XDestroyWindow(display, window);
        XCloseDisplay(display);
#endif
    }

    VkResult surface(VkInstance instance, VkSurfaceKHR* result) const {
#ifdef _WIN32
        VkWin32SurfaceCreateInfoKHR info{VK_STRUCTURE_TYPE_WIN32_SURFACE_CREATE_INFO_KHR};
        info.hinstance = GetModuleHandleW(nullptr);
        info.hwnd = window;
        return vkCreateWin32SurfaceKHR(instance, &info, nullptr, result);
#elif defined(RIKO_XLIB_WSI)
        VkXlibSurfaceCreateInfoKHR info{VK_STRUCTURE_TYPE_XLIB_SURFACE_CREATE_INFO_KHR};
        info.dpy = display;
        info.window = window;
        return vkCreateXlibSurfaceKHR(instance, &info, nullptr, result);
#else
        (void)instance;
        (void)result;
        return VK_ERROR_EXTENSION_NOT_PRESENT;
#endif
    }

    void pump() const {
#ifdef _WIN32
        MSG message{};
        while (PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE)) {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
        if (!IsWindow(window)) throw std::runtime_error("Vulkan probe window was closed");
#elif defined(RIKO_XLIB_WSI)
        while (XPending(display)) {
            XEvent event{};
            XNextEvent(display, &event);
            if (event.type == ClientMessage && event.xclient.format == 32 &&
                static_cast<Atom>(event.xclient.data.l[0]) == closeRequest)
                throw std::runtime_error("Vulkan probe window was closed");
        }
#endif
    }
};
