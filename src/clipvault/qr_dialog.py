import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gdk, GLib
import io


class QRDialog(Adw.Dialog):
    def __init__(self, sync_server):
        super().__init__()
        self.set_title("Connect Phone")
        self.set_content_width(360)
        self.sync_server = sync_server
        urls = sync_server.phone_urls()
        phone_url = urls[0]

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.set_margin_top(24)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)

        title = Gtk.Label(label="📱 Scan to Connect")
        title.add_css_class("title-2")
        box.append(title)

        offline = urls[0].startswith("http://127.0.0.1:")
        sub = Gtk.Label(label="Connect this PC to Wi-Fi first,\nthen open this window again" if offline
                        else "Open your phone camera and\nscan the QR code")
        sub.set_justify(Gtk.Justification.CENTER)
        sub.add_css_class("dim-label")
        box.append(sub)

        qr_image = self._generate_qr_widget(phone_url)
        box.append(qr_image)

        url_list = Gtk.ListBox()
        url_list.set_selection_mode(Gtk.SelectionMode.NONE)
        url_list.add_css_class("boxed-list")
        box.append(url_list)
        for i, url in enumerate(urls):
            url_row = Adw.ActionRow()
            url_row.set_title(GLib.markup_escape_text(url.split("/?")[0]))
            url_row.set_subtitle("Or open this link on your phone" if i == 0 else "Another network on this PC")
            copy_btn = Gtk.Button(label="Copy")
            copy_btn.set_valign(Gtk.Align.CENTER)
            copy_btn.add_css_class("pill")
            copy_btn.connect("clicked", self._on_copy_url, url)
            url_row.add_suffix(copy_btn)
            url_list.append(url_row)

        self.status_label = Gtk.Label()
        self.status_label.add_css_class("dim-label")
        box.append(self.status_label)

        self.hint = Gtk.Label()
        self.hint.set_wrap(True)
        self.hint.set_justify(Gtk.Justification.CENTER)
        self.hint.add_css_class("caption")
        self.hint.add_css_class("dim-label")
        self.hint.set_selectable(True)
        self.hint.set_visible(False)
        port = sync_server.port
        self.hint.set_label(
            "Phone can't connect? Both devices must be on the same Wi-Fi, and guest networks often block "
            f"devices from reaching each other. Your firewall may also block port {port}:\n"
            f"Fedora: sudo firewall-cmd --add-port={port}/tcp\n"
            f"Ubuntu: sudo ufw allow {port}/tcp"
        )
        box.append(self.hint)

        self._update_status(sync_server.get_connected_count())
        self.sync_server.add_listener(self._update_status)
        self._hint_timer = GLib.timeout_add_seconds(15, self._show_hint)
        self.connect("closed", self._on_closed)

        close_btn = Gtk.Button(label="Done")
        close_btn.add_css_class("pill")
        close_btn.add_css_class("suggested-action")
        close_btn.connect("clicked", self._on_close)
        box.append(close_btn)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_child(box)
        self.set_child(scroller)

    def _update_status(self, count):
        if count > 0:
            self.status_label.set_label(f"🟢 {count} phone(s) connected")
            self.hint.set_visible(False)
        else:
            self.status_label.set_label("🔴 No phone connected")
        return False

    def _show_hint(self):
        self._hint_timer = 0
        if self.sync_server.get_connected_count() == 0:
            self.hint.set_visible(True)
        return False

    def _on_closed(self, dialog):
        self.sync_server.remove_listener(self._update_status)
        if self._hint_timer:
            GLib.source_remove(self._hint_timer)
            self._hint_timer = 0

    def _generate_qr_widget(self, url):
        try:
            import qrcode
            qr = qrcode.QRCode(border=2)
            qr.add_data(url)
            qr.make(fit=True)
            qr.box_size = max(3, 240 // (qr.modules_count + 2 * qr.border))
            buffer = io.BytesIO()
            qr.make_image(fill_color="black", back_color="white").save(buffer, format="PNG")
            texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(buffer.getvalue()))
        except (ImportError, OSError, ValueError, GLib.Error) as e:
            label = Gtk.Label(label=f"QR code unavailable\n\n{e}")
            label.add_css_class("dim-label")
            label.set_justify(Gtk.Justification.CENTER)
            return label
        picture = Gtk.Picture.new_for_paintable(texture)
        picture.set_can_shrink(False)
        picture.set_halign(Gtk.Align.CENTER)
        picture.update_property([Gtk.AccessibleProperty.LABEL], ["QR code to connect your phone"])
        return picture

    def _on_copy_url(self, btn, url):
        display = self.get_display()
        if display:
            display.get_clipboard().set(url)

    def _on_close(self, btn):
        self.close()
