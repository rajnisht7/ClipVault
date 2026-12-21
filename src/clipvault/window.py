import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
import os
from gi.repository import Gtk, Adw, GLib
from clipvault.database import get_clips, toggle_pin, delete_clip, clear_all
from clipvault.clipboard import ClipboardMonitor, thumbnail_path
from clipvault.sync_server import SyncServer


def icon_button(icon, label, callback, *args):
    button = Gtk.Button()
    button.set_icon_name(icon)
    button.set_tooltip_text(label)
    button.update_property([Gtk.AccessibleProperty.LABEL], [label])
    button.add_css_class("flat")
    button.connect("clicked", callback, *args)
    return button


class ClipVaultWindow(Adw.ApplicationWindow):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_title("ClipVault")
        self.set_default_size(420, 600)

        self.monitor = ClipboardMonitor(on_new_clip=self._on_pc_clip)
        self.monitor.on_mode_change = self._update_banner

        self.sync_server = SyncServer(on_new_clip=self._show_new_clip)
        self.sync_server.set_clipboard_monitor(self.monitor)
        self.sync_server.add_listener(self._on_connection_change)

        # ── Layout ──────────────────────────────────────────────────────────
        toolbar_view = Adw.ToolbarView()
        self.set_content(toolbar_view)

        header = Adw.HeaderBar()

        self.window_title = Adw.WindowTitle()
        self.window_title.set_title("ClipVault")
        self.window_title.set_subtitle("Clipboard History")
        header.set_title_widget(self.window_title)

        header.pack_start(icon_button("phone-symbolic", "Connect Phone", self._on_phone_connect))

        clear_btn = Gtk.Button(label="Clear")
        clear_btn.add_css_class("destructive-action")
        clear_btn.connect("clicked", self._on_clear)
        header.pack_end(clear_btn)

        toolbar_view.add_top_bar(header)

        content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        toolbar_view.set_content(content_box)

        self.banner = Adw.Banner()
        self.banner.set_title("On this desktop, copies are saved only while ClipVault is focused")
        self.banner.set_button_label("Dismiss")
        self.banner.connect("button-clicked", lambda b: b.set_revealed(False))
        content_box.append(self.banner)

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Search clipboard history...")
        self.search_entry.set_hexpand(True)
        self.search_entry.set_margin_top(8)
        self.search_entry.set_margin_bottom(4)
        self.search_entry.set_margin_start(12)
        self.search_entry.set_margin_end(12)
        # Search triggers full rebuild (unavoidable when filtering)
        self.search_entry.connect("search-changed", self._on_search)
        content_box.append(self.search_entry)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        content_box.append(scrolled)

        self.list_box = Gtk.ListBox()
        self.list_box.set_selection_mode(Gtk.SelectionMode.NONE)
        self.list_box.add_css_class("boxed-list")
        self.list_box.set_margin_top(4)
        self.list_box.set_margin_bottom(8)
        self.list_box.set_margin_start(12)
        self.list_box.set_margin_end(12)
        scrolled.set_child(self.list_box)

        # Initial full load
        self._full_rebuild()

    def start_monitor(self, display):
        self.monitor.start(display)
        self._update_banner()

    def _update_banner(self):
        self.banner.set_revealed(not self.monitor.background)

    # ── Clipboard events ─────────────────────────────────────────────────────

    def _on_pc_clip(self, kind, value):
        self._show_new_clip()
        self.sync_server.broadcast_from_pc(kind, value)

    def _show_new_clip(self):
        if self.search_entry.get_text():
            self._full_rebuild()
        else:
            clips = get_clips(limit=1)
            if clips:
                self._prepend_row(clips[0])

    # ── Search ───────────────────────────────────────────────────────────────

    def _on_search(self, entry):
        # Search always does full rebuild with filter
        self._full_rebuild()

    # ── Full rebuild — only for initial load, search, clear, pin, delete ─────

    def _full_rebuild(self):
        search = self.search_entry.get_text()
        clips = get_clips(search=search)

        # Remove all existing rows
        child = self.list_box.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.list_box.remove(child)
            child = nxt

        if not clips:
            row = Adw.ActionRow()
            row.set_title("No clips found")
            row.set_subtitle("Copy something to get started!")
            row._is_empty_state = True  # flag so _prepend_row can identify it
            self.list_box.append(row)
            return

        for clip in clips:
            self.list_box.append(self._build_row(clip))

    # ── Prepend single row — for new clips ───────────────────────────────────

    def _prepend_row(self, clip):
        """Insert new row at top. Only removes the empty-state placeholder if present."""
        first = self.list_box.get_row_at_index(0)
        if first:
            # has_class on the child widget, not the row itself
            # Use a simpler approach: store a flag on the widget
            if getattr(first, '_is_empty_state', False):
                self.list_box.remove(first)

        row = self._build_row(clip)
        self.list_box.prepend(row)

    # ── Row builder ──────────────────────────────────────────────────────────

    def _build_row(self, clip):
        clip_id, clip_type, content, image_path, preview, timestamp, pinned = clip

        row = Adw.ActionRow()
        row.set_title(GLib.markup_escape_text((preview or "")[:60]))
        row.set_subtitle(timestamp)
        if pinned:
            row.add_css_class("accent")

        if clip_type == 'image' and image_path:
            thumb = thumbnail_path(image_path)
            source = thumb if os.path.exists(thumb) else image_path
            if os.path.exists(source):
                image = Gtk.Image.new_from_file(source)
                image.set_pixel_size(48)
                row.add_prefix(image)
            else:
                row.add_prefix(Gtk.Image.new_from_icon_name("image-x-generic"))
        else:
            row.add_prefix(Gtk.Image.new_from_icon_name("edit-paste-symbolic"))

        btn_box = Gtk.Box(spacing=4)
        btn_box.set_valign(Gtk.Align.CENTER)

        btn_box.append(icon_button("edit-copy-symbolic", "Copy", self._on_copy, content, image_path, clip_type))

        pin_btn = icon_button("view-pin-symbolic", "Unpin" if pinned else "Pin", self._on_pin, clip_id)
        if pinned:
            pin_btn.add_css_class("accent")
        btn_box.append(pin_btn)

        del_btn = icon_button("edit-delete-symbolic", "Delete", self._on_delete, clip_id)
        del_btn.add_css_class("destructive-action")
        btn_box.append(del_btn)

        row.add_suffix(btn_box)
        return row

    # ── Actions ──────────────────────────────────────────────────────────────

    def _on_copy(self, btn, content, image_path, clip_type):
        if clip_type == 'text' and content:
            self.monitor.set_text(content)
        elif clip_type == 'image' and image_path:
            self.monitor.set_image(image_path)

    def _on_pin(self, btn, clip_id):
        toggle_pin(clip_id)
        self._full_rebuild()  # pin reorders list — rebuild needed

    def _on_delete(self, btn, clip_id):
        delete_clip(clip_id)
        self._full_rebuild()

    def _on_connection_change(self, count):
        if count > 0:
            self.window_title.set_subtitle(f"📱 {count} phone{'s' if count > 1 else ''} connected")
        else:
            self.window_title.set_subtitle("Clipboard History")
        return False

    def _on_phone_connect(self, btn):
        if self.sync_server.start() is None:
            dialog = Adw.AlertDialog()
            dialog.set_heading("Phone Sync Unavailable")
            dialog.set_body(f"ClipVault could not open a network port for phone sync.\n\n{self.sync_server.error}")
            dialog.add_response("ok", "OK")
            dialog.present(self)
            return
        from clipvault.qr_dialog import QRDialog
        QRDialog(self.sync_server).present(self)

    def _on_clear(self, btn):
        dialog = Adw.AlertDialog()
        dialog.set_heading("Clear History?")
        dialog.set_body("All unpinned clips will be deleted.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("clear", "Clear")
        dialog.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", self._on_clear_response)
        dialog.present(self)

    def _on_clear_response(self, dialog, response):
        if response == "clear":
            clear_all()
            self._full_rebuild()
