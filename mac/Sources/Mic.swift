import AVFoundation
import Foundation

/// "Softfall --mic NAME" writes the microphone to stdout as 16 kHz mono. The brain's ears run it, so the permission stays with the app.
final class Mic: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate {
    private let name: String
    private let session = AVCaptureSession()
    private let out = AVCaptureAudioDataOutput()
    private let control = DispatchQueue(label: "mic.control")
    private var device: AVCaptureDevice?
    private var input: AVCaptureDeviceInput?
    private var observers: [NSObjectProtocol] = []
    private var errorTimes: [Double] = []

    init(_ name: String) {
        self.name = name
        super.init()
    }

    static func all() -> [AVCaptureDevice] {
        AVCaptureDevice.DiscoverySession(deviceTypes: [.microphone, .external], mediaType: .audio, position: .unspecified).devices
    }

    static func run(_ name: String) -> Never {
        signal(SIGPIPE, SIG_IGN)
        let mic = Mic(name)
        mic.start()
        withExtendedLifetime(mic) { dispatchMain() }
    }

    private func start() {
        out.audioSettings = [AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 16000, AVNumberOfChannelsKey: 1, AVLinearPCMBitDepthKey: 16,
                             AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false, AVLinearPCMIsNonInterleaved: false]
        out.setSampleBufferDelegate(self, queue: DispatchQueue(label: "mic"))
        guard session.canAddOutput(out) else { exit(1) }
        session.addOutput(out)
        let center = NotificationCenter.default
        observers.append(center.addObserver(forName: AVCaptureDevice.wasDisconnectedNotification, object: nil, queue: nil) { [weak self] n in
            let dead = (n.object as? AVCaptureDevice)?.uniqueID
            self?.control.async {
                guard let self else { return }
                if let dead, let current = self.device?.uniqueID, dead != current { return }
                if !self.rebind(excluding: dead) { self.fail() }
            }
        })
        observers.append(center.addObserver(forName: AVCaptureSession.runtimeErrorNotification, object: session, queue: nil) { [weak self] _ in
            self?.control.async {
                guard let self else { return }
                let now = ProcessInfo.processInfo.systemUptime
                self.errorTimes = self.errorTimes.filter { now - $0 < 5 } + [now]
                if self.errorTimes.count > 2 || !self.rebind() { self.fail() }
            }
        })
        observers.append(center.addObserver(forName: AVCaptureSession.wasInterruptedNotification, object: session, queue: nil) { [weak self] _ in
            self?.control.async {
                guard let self else { return }
                let dead = self.device?.isConnected == false ? self.device?.uniqueID : nil
                if !self.rebind(excluding: dead) { self.fail() }
            }
        })
        control.sync {
            if !rebind() { fail() }
        }
    }

    static func pickDevice(named name: String, excluding deadID: String? = nil) -> AVCaptureDevice? {
        if name.isEmpty {
            if let def = AVCaptureDevice.default(for: .audio), def.uniqueID != deadID, def.isConnected { return def }
            return all().first { $0.uniqueID != deadID && $0.isConnected }
        }
        return all().first { $0.uniqueID == name && $0.uniqueID != deadID && $0.isConnected }
    }

    private func pick(excluding deadID: String?) -> AVCaptureDevice? {
        Self.pickDevice(named: name, excluding: deadID)
    }

    private func rebind(excluding deadID: String? = nil) -> Bool {
        guard let next = pick(excluding: deadID), let nextInput = try? AVCaptureDeviceInput(device: next) else { return false }
        session.beginConfiguration()
        if let old = input { session.removeInput(old) }
        guard session.canAddInput(nextInput) else {
            session.commitConfiguration()
            return false
        }
        session.addInput(nextInput)
        session.commitConfiguration()
        device = next
        input = nextInput
        if !session.isRunning { session.startRunning() }
        return session.isRunning
    }

    private func fail() -> Never {
        session.stopRunning()
        exit(1)
    }

    func captureOutput(_: AVCaptureOutput, didOutput sample: CMSampleBuffer, from _: AVCaptureConnection) {
        guard let block = CMSampleBufferGetDataBuffer(sample) else { return }
        var data = [UInt8](repeating: 0, count: CMBlockBufferGetDataLength(block))
        CMBlockBufferCopyDataBytes(block, atOffset: 0, dataLength: data.count, destination: &data)
        var sent = 0
        while sent < data.count {
            let n = data.withUnsafeBytes { write(1, $0.baseAddress! + sent, data.count - sent) }
            if n < 0 && errno == EINTR { continue }
            if n <= 0 { exit(0) }
            sent += n
        }
    }
}
