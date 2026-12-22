// CarlEgid overlay (DESK-D1): the desktop agent's ink (virtual pointer, arrows, boxes, circles, highlights, notes) and
// its status bar, drawn by GNOME Shell above every window, so the owner sees them over any program on GNOME Wayland.
//
// What it does, and nothing else:
//   - it listens on ONE local socket, $XDG_RUNTIME_DIR/carlegid-overlay/overlay.sock (folder 0700, socket 0600), and
//     accepts a connection only from a process of the same user (the kernel's peer credentials); one connection at a
//     time (a newer one replaces the old, whose ink is cleared);
//   - it draws only what that connection sends (protocol.js checks every line); the ink layer is NOT reactive, so every
//     click, wheel and key goes to the window under it; only the bar's two buttons (Clear, Stop) take a click, and
//     they only tell CarlEgid, which decides;
//   - it never reads the screen, never sends input, never opens a network connection, never starts a program;
//   - the connection closing (CarlEgid stopped) clears everything; disabling the extension (also the lock screen)
//     removes the actors and the socket.
// Coordinates are the stage's logical pixels. Installed by scripts/install/install_gnome_overlay.py (--user).

import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import {PROTO, cleanBar, line, parse} from './protocol.js';

const SOCKET_DIR = 'carlegid-overlay';
const SOCKET_NAME = 'overlay.sock';
const HIDE_ACK_MS = 200;                 // a hide is acknowledged after the next frame, or after this at most
const INK = [1.0, 0.62, 0.11];           // amber outlined in near-black: readable on light and dark screens
const OUTLINE = [0.07, 0.07, 0.09];
const NOTE_STYLE = 'color: #ffffff; background-color: rgba(23, 23, 31, 0.88); border: 2px solid #ff9e1c; ' +
    'border-radius: 6px; padding: 4px 8px; font-size: 14px;';
const BAR_STYLE = 'color: #ffffff; background-color: rgba(23, 23, 31, 0.92); border: 2px solid #ff9e1c; ' +
    'border-radius: 10px; padding: 6px 10px; spacing: 4px; font-size: 13px;';
const BUTTON_STYLE = 'padding: 2px 10px; margin-top: 4px; margin-right: 6px; border-radius: 6px; ' +
    'background-color: rgba(255, 158, 28, 0.25); color: #ffffff;';
const encoder = new TextEncoder();

export default class CarlEgidOverlay extends Extension {
    enable() {
        this._items = [];
        this._bar = cleanBar(null);
        this._hidden = false;
        this._client = null;
        this._pending = new Set();
        this._uid = new Gio.Credentials().get_unix_user();
        this._buildActors();
        this._listen();
    }

    disable() {
        this._drop(this._client);
        for (const finish of [...this._pending])
            finish();
        this._pending = null;
        if (this._service) {
            this._service.stop();
            this._service.close();
            this._service = null;
        }
        if (this._socketPath) {
            try {
                Gio.File.new_for_path(this._socketPath).delete(null);
            } catch {
                // already gone
            }
            this._socketPath = null;
        }
        if (this._monitorsId) {
            Main.layoutManager.disconnect(this._monitorsId);
            this._monitorsId = 0;
        }
        for (const actor of [this._layer, this._barBox]) {
            Main.layoutManager.removeChrome(actor);
            actor.destroy();
        }
        this._layer = this._area = this._notes = this._barBox = this._barLines = null;
        this._clearButton = this._stopButton = null;
    }

    // ---- the actors
    _buildActors() {
        this._layer = new St.Widget({reactive: false, can_focus: false, x: 0, y: 0, visible: false});
        this._area = new St.DrawingArea({reactive: false, x: 0, y: 0});
        this._area.connect('repaint', area => this._paint(area));
        this._notes = new St.Widget({reactive: false, x: 0, y: 0});
        this._layer.add_child(this._area);
        this._layer.add_child(this._notes);
        Main.layoutManager.addTopChrome(this._layer, {affectsInputRegion: false});

        this._barBox = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL, reactive: true,
            style: BAR_STYLE, visible: false});
        this._barLines = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL, reactive: false});
        const buttons = new St.BoxLayout({reactive: false});
        this._clearButton = new St.Button({label: 'Clear', can_focus: false, style: BUTTON_STYLE});
        this._stopButton = new St.Button({label: 'Stop', can_focus: false, style: BUTTON_STYLE});
        this._clearButton.connect('clicked', () => this._send(this._client, {event: 'clear', name: 'clear'}));
        this._stopButton.connect('clicked', () => this._send(this._client, {event: 'stop', name: 'stop'}));
        buttons.add_child(this._clearButton);
        buttons.add_child(this._stopButton);
        this._barBox.add_child(this._barLines);
        this._barBox.add_child(buttons);
        this._barBox.connect('notify::width', () => this._placeBar());
        Main.layoutManager.addTopChrome(this._barBox, {affectsInputRegion: true});
        this._monitorsId = Main.layoutManager.connect('monitors-changed', () => this._resize());
        this._resize();
    }

    _resize() {
        const [width, height] = [global.stage.width, global.stage.height];
        for (const actor of [this._layer, this._area, this._notes])
            actor.set_size(width, height);
        this._area.queue_repaint();
        this._placeBar();
    }

    _placeBar() {
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor || !this._barBox)
            return;
        const top = Main.panel ? Main.panel.height : 0;
        this._barBox.set_position(Math.round(monitor.x + (monitor.width - this._barBox.width) / 2),
            monitor.y + top + 8);
    }

    _redraw() {
        this._layer.visible = !this._hidden && this._items.length > 0;
        this._notes.destroy_all_children();
        for (const item of this._items) {
            const text = item.kind === 'note' ? item.text : item.kind === 'pointer' ? item.label : '';
            if (!text)
                continue;
            const note = new St.Label({text, reactive: false, style: NOTE_STYLE});
            note.set_position(item.kind === 'pointer' ? item.x + 22 : item.x, item.kind === 'pointer' ? item.y + 24
                : item.y);
            this._notes.add_child(note);
        }
        this._area.queue_repaint();
        this._barLines.destroy_all_children();
        for (const text of this._bar.lines)
            this._barLines.add_child(new St.Label({text, reactive: false}));
        this._clearButton.label = this._bar.labels.clear;
        this._stopButton.label = this._bar.labels.stop;
        this._barBox.visible = !this._hidden && this._bar.show;
        this._placeBar();
    }

    _paint(area) {
        const cr = area.get_context();
        const [surfaceWidth] = area.get_surface_size();
        const scale = area.width > 0 ? surfaceWidth / area.width : 1;
        cr.scale(scale, scale);
        for (const item of this._items) {
            cr.newPath();
            if (item.kind === 'box' || item.kind === 'highlight') {
                cr.rectangle(item.x, item.y, item.w, item.h);
                if (item.kind === 'highlight') {
                    cr.setSourceRGBA(...INK, 0.22);
                    cr.fillPreserve();
                }
                this._stroke(cr);
            } else if (item.kind === 'circle') {
                cr.arc(item.x, item.y, item.r, 0, 2 * Math.PI);
                this._stroke(cr);
            } else if (item.kind === 'arrow') {
                const angle = Math.atan2(item.y2 - item.y, item.x2 - item.x);
                cr.moveTo(item.x, item.y);
                cr.lineTo(item.x2, item.y2);
                for (const side of [-0.5, 0.5]) {
                    cr.moveTo(item.x2, item.y2);
                    cr.lineTo(item.x2 - 16 * Math.cos(angle + side), item.y2 - 16 * Math.sin(angle + side));
                }
                this._stroke(cr);
            } else if (item.kind === 'pointer') {
                const shape = [[0, 22], [6, 17], [10, 26], [14, 24], [10, 15], [17, 15]];
                cr.moveTo(item.x, item.y);
                for (const [dx, dy] of shape)
                    cr.lineTo(item.x + dx, item.y + dy);
                cr.closePath();
                cr.setSourceRGBA(...INK, 1);
                cr.fillPreserve();
                cr.setSourceRGBA(...OUTLINE, 0.95);
                cr.setLineWidth(2);
                cr.stroke();
            }
        }
        cr.$dispose();
    }

    _stroke(cr) {
        cr.setSourceRGBA(...OUTLINE, 0.9);
        cr.setLineWidth(6);
        cr.strokePreserve();
        cr.setSourceRGBA(...INK, 1);
        cr.setLineWidth(3);
        cr.stroke();
    }

    // ---- the socket
    _listen() {
        const folder = GLib.build_filenamev([GLib.get_user_runtime_dir(), SOCKET_DIR]);
        if (GLib.mkdir_with_parents(folder, 0o700) !== 0)
            throw new Error(`CarlEgid overlay: cannot create ${folder}`);
        Gio.File.new_for_path(folder).set_attribute_uint32('unix::mode', 0o700,
            Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
        this._socketPath = GLib.build_filenamev([folder, SOCKET_NAME]);
        const file = Gio.File.new_for_path(this._socketPath);
        try {
            file.delete(null);                  // a socket left by a previous shell
        } catch {
            // none
        }
        this._service = new Gio.SocketService();
        this._service.add_address(Gio.UnixSocketAddress.new(this._socketPath), Gio.SocketType.STREAM,
            Gio.SocketProtocol.DEFAULT, null);
        file.set_attribute_uint32('unix::mode', 0o600, Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
        this._service.connect('incoming', (_service, connection) => {
            this._accept(connection);
            return true;
        });
        this._service.start();
    }

    _accept(connection) {
        let uid = -1;
        try {
            uid = connection.get_socket().get_credentials().get_unix_user();
        } catch {
            uid = -1;
        }
        if (uid !== this._uid) {               // only CarlEgid running as this same user
            try {
                connection.close(null);
            } catch {
                // closed
            }
            return;
        }
        this._drop(this._client);
        const socket = connection.get_socket();
        socket.set_blocking(false);            // a write never waits: a peer that stops reading is dropped
        const client = {connection, socket, cancel: new Gio.Cancellable(),
            input: new Gio.DataInputStream({base_stream: connection.get_input_stream(), close_base_stream: false})};
        this._client = client;
        this._read(client);
    }

    _read(client) {
        client.input.read_line_async(GLib.PRIORITY_DEFAULT, client.cancel, (stream, result) => {
            let text = null;
            try {
                [text] = stream.read_line_finish_utf8(result);
            } catch {
                text = null;
            }
            if (client !== this._client)
                return;
            if (text === null || !this._handle(client, text)) {
                this._drop(client);
                return;
            }
            this._read(client);
        });
    }

    _handle(client, text) {
        const message = parse(text);
        if (message === null || message.op === 'quit')
            return false;
        if (message.op === 'hello')
            return this._send(client, {ready: 1, proto: PROTO, uuid: this.metadata.uuid,
                version: this.metadata.version ?? 0});
        if (message.op === 'draw') {
            this._items = message.items;
            this._bar = message.bar;
            this._redraw();
        } else if (message.op === 'hide' || message.op === 'show') {
            const shown = this._layer.visible || this._barBox.visible;
            this._hidden = message.op === 'hide';
            this._redraw();
            if (this._hidden && shown) {
                this._afterFrame(() => this._send(client, {ack: message.seq, op: message.op}));
                return true;
            }
        }
        return this._send(client, {ack: message.seq, op: message.op});
    }

    _afterFrame(callback) {
        // the hide is acknowledged once a frame without the ink was painted: a frame captured after it has none
        let paintId = 0, timeoutId = 0;
        const finish = () => {
            if (!this._pending?.delete(finish))
                return;
            if (paintId)
                global.stage.disconnect(paintId);
            if (timeoutId)
                GLib.source_remove(timeoutId);
            paintId = timeoutId = 0;
            callback();
        };
        this._pending.add(finish);
        paintId = global.stage.connect('after-paint', finish);
        timeoutId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, HIDE_ACK_MS, () => {
            timeoutId = 0;
            finish();
            return GLib.SOURCE_REMOVE;
        });
        global.stage.queue_redraw();
    }

    _send(client, object) {
        if (!client || client !== this._client)
            return false;
        try {
            const bytes = encoder.encode(line(object));
            if (client.socket.send(bytes, null) === bytes.length)
                return true;
        } catch {
            // the peer is gone, or stopped reading
        }
        this._drop(client);
        return false;
    }

    _drop(client) {
        if (!client)
            return;
        if (client === this._client) {
            this._client = null;
            this._items = [];
            this._bar = cleanBar(null);
            this._hidden = false;
            if (this._layer)
                this._redraw();
        }
        client.cancel.cancel();
        try {
            client.connection.close(null);
        } catch {
            // closed
        }
    }
}
