"""CLI subcommand handlers for ALPORA Command Pattern."""
from .arcade_cmd import handle_arcade
from .demo_cmd import handle_demo
from .desktop_cmd import (
    handle_control,
    handle_dotfiles,
    handle_lock_date,
    handle_lock_media,
    handle_osd,
    handle_project,
    handle_wallpaper,
    handle_windows_drives,
)
from .dev_cmd import handle_dev
from .doctor_cmd import handle_doctor, handle_preflight
from .exe_cmd import handle_exe
from .game_cmd import handle_game
from .memory_cmd import handle_memory
from .monitor_cmd import handle_monitor
from .organizer_cmd import handle_organizer
from .panel_cmd import (
    handle_clipboard,
    handle_display_project,
    handle_launcher,
    handle_notifications,
    handle_overview,
    handle_power_menu,
    handle_quick_settings,
    handle_toggle_mode,
    handle_welcome,
    open_welcome,
)
from .phone_cmd import handle_phone
from .pip_cmd import handle_pip
from .privacy_cmd import handle_privacy
from .properties_cmd import handle_properties
from .rice_cmd import handle_rice
from .running_apps_cmd import handle_clipboard_serve, handle_running_apps
from .screen_cmd import handle_screen
from .security_cmd import handle_security
from .service_cmd import handle_service
from .shortcuts_cmd import handle_shortcuts
from .snapshot_cmd import handle_snapshot
from .storage_cmd import handle_storage
from .tasks_cmd import handle_task_manager, handle_tasks, open_task_manager
from .theme_cmd import (
    handle_appearance,
    handle_assets,
    handle_palette_extract,
    handle_theme,
    handle_timeline,
    handle_toolkit_refresh,
    handle_widgets,
)
from .update_cmd import handle_update
from .watchdog_cmd import handle_watchdog
from .wellbeing_cmd import handle_wellbeing
from .widget_cmd import handle_widget

__all__ = [
    "handle_appearance",
    "handle_arcade",
    "handle_assets",
    "handle_clipboard",
    "handle_clipboard_serve",
    "handle_control",
    "handle_demo",
    "handle_dev",
    "handle_display_project",
    "handle_doctor",
    "handle_dotfiles",
    "handle_exe",
    "handle_game",
    "handle_launcher",
    "handle_lock_date",
    "handle_lock_media",
    "handle_memory",
    "handle_monitor",
    "handle_notifications",
    "handle_organizer",
    "handle_osd",
    "handle_overview",
    "handle_palette_extract",
    "handle_phone",
    "handle_pip",
    "handle_power_menu",
    "handle_preflight",
    "handle_privacy",
    "handle_project",
    "handle_properties",
    "handle_quick_settings",
    "handle_rice",
    "handle_running_apps",
    "handle_screen",
    "handle_security",
    "handle_service",
    "handle_shortcuts",
    "handle_snapshot",
    "handle_storage",
    "handle_task_manager",
    "handle_tasks",
    "handle_theme",
    "handle_timeline",
    "handle_toggle_mode",
    "handle_toolkit_refresh",
    "handle_update",
    "handle_wallpaper",
    "handle_watchdog",
    "handle_welcome",
    "handle_wellbeing",
    "handle_widget",
    "handle_widgets",
    "handle_windows_drives",
    "open_task_manager",
    "open_welcome",
]
