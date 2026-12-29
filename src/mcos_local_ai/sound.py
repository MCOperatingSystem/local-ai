# SPDX-License-Identifier: GPL-3.0-or-later
"""The microphone and the speakers on Windows and Mac (Linux has parec and paplay for that): a small
program of its own, "record RATE" writes the sound it hears to its output, "play RATE" plays its input.
16 bit, one channel."""

import sys

from PyQt6.QtCore import QBuffer, QByteArray, QCoreApplication, QIODevice, QMicrophonePermission, Qt, QTimer
from PyQt6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QAudioSource, QMediaDevices


def shape(rate):
    f = QAudioFormat()
    f.setSampleRate(rate)
    f.setChannelCount(1)
    f.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    return f


def fail(text):
    sys.stderr.write(text)
    sys.stderr.flush()
    QCoreApplication.exit(1)


def record(app, rate):
    out, keep = sys.stdout.buffer, []

    def start():
        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            return fail("There's no microphone.")
        source = QAudioSource(device, shape(rate))
        heard = source.start()
        if heard is None or source.error() != QAudio.Error.NoError:
            return fail("Another program may be using it, or the system doesn't allow it.")
        keep.extend((source, heard))
        heard.readyRead.connect(lambda: send(heard.readAll().data()))

    def send(data):
        try:
            out.write(data)
            out.flush()
        except OSError:
            app.exit(0)                   # nobody listens any more

    def answered(permission):
        if app.checkPermission(permission) == Qt.PermissionStatus.Granted:
            start()
        else:
            fail("Allow MCOS AI to use the microphone in the system's privacy settings.")

    def ask():
        permission = QMicrophonePermission()
        if app.checkPermission(permission) == Qt.PermissionStatus.Undetermined:
            app.requestPermission(permission, answered)
        else:
            answered(permission)
    QTimer.singleShot(0, ask)
    return app.exec()


def play(app, rate):
    sound = QByteArray(sys.stdin.buffer.read())
    device = QMediaDevices.defaultAudioOutput()
    if device.isNull():
        sys.stderr.write("There are no speakers.")
        return 1
    buf = QBuffer(sound)
    buf.open(QIODevice.OpenModeFlag.ReadOnly)
    sink = QAudioSink(device, shape(rate))

    def changed(state):
        if state == QAudio.State.IdleState and buf.atEnd():
            QTimer.singleShot(150, app.quit)       # (the last bit is still in the sound card)
        elif state == QAudio.State.StoppedState:
            app.exit(1)
    sink.stateChanged.connect(changed)
    sink.start(buf)
    if sink.error() != QAudio.Error.NoError:
        return 1
    return app.exec()


def main(what, rate):
    app = QCoreApplication(sys.argv[:1])
    return {"record": record, "play": play}[what](app, int(rate))


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
