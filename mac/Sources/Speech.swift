import AVFoundation
import CoreMedia
import Foundation
import Speech

/// "Softfall --speech [--mic NAME] [--locale ID] [--stdin] [--check]"
/// Optional native macOS 26+ SpeechAnalyzer/SpeechTranscriber helper streaming JSONL
/// {"t":"partial"|"final", "text":..., "at":...} to stdout, with clean fallback exit (code 2)
/// on older macOS or when SpeechAnalyzer assets are unavailable.
enum Speech {
    struct Config {
        var microphone = ""
        var locale = ""
        var useStdin = false
        var checkOnly = false
    }

    static func parse(_ args: [String]) -> Config {
        var cfg = Config()
        var i = 0
        while i < args.count {
            let arg = args[i]
            switch arg {
            case "--check":
                cfg.checkOnly = true
            case "--stdin":
                cfg.useStdin = true
            case "--mic":
                if i + 1 < args.count {
                    i += 1
                    cfg.microphone = args[i]
                }
            case "--locale":
                if i + 1 < args.count {
                    i += 1
                    cfg.locale = args[i]
                }
            default:
                if !arg.hasPrefix("--") && cfg.microphone.isEmpty {
                    cfg.microphone = arg
                }
            }
            i += 1
        }
        return cfg
    }

    static func emit(_ payload: [String: Any]) {
        var out = payload
        if out["at"] == nil {
            out["at"] = ProcessInfo.processInfo.systemUptime
        }
        guard let data = try? JSONSerialization.data(withJSONObject: out, options: []),
              var line = String(data: data, encoding: .utf8)
        else { return }
        line.append("\n")
        line.withCString { ptr in
            var remaining = strlen(ptr)
            var offset = 0
            while remaining > 0 {
                let n = write(1, ptr.advanced(by: offset), remaining)
                if n > 0 {
                    offset += n
                    remaining -= n
                } else if n < 0 && errno == EINTR {
                    continue
                } else {
                    exit(0)
                }
            }
        }
    }

    static func run(_ args: [String] = []) -> Never {
        signal(SIGPIPE, SIG_IGN)
        setvbuf(stdout, nil, _IOLBF, 0)
        let cfg = parse(args)
        #if compiler(>=6.2)
        if #available(macOS 26.0, *) {
            Task.detached {
                let code = await NativeSpeechRunner.run(cfg)
                exit(code)
            }
            dispatchMain()
        } else {
            emit(["t": "unavailable", "reason": "macOS 26 or later is required for SpeechAnalyzer"])
            exit(2)
        }
        #else
        _ = cfg
        emit(["t": "unavailable", "reason": "Built without macOS 26 SDK SpeechAnalyzer support"])
        exit(2)
        #endif
    }

    static func run(microphone: String, locale: String = "") -> Never {
        var args: [String] = []
        if !microphone.isEmpty {
            args.append(contentsOf: ["--mic", microphone])
        }
        if !locale.isEmpty {
            args.append(contentsOf: ["--locale", locale])
        }
        run(args)
    }
}

#if compiler(>=6.2)
@available(macOS 26.0, *)
private enum NativeSpeechRunner {
    static func resolveLocale(_ requested: String) async -> Locale? {
        if !requested.isEmpty {
            return await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: requested))
        }
        let installed = await SpeechTranscriber.installedLocales
        if let exact = await SpeechTranscriber.supportedLocale(equivalentTo: Locale.current) {
            if installed.contains(where: { $0.identifier(.bcp47) == exact.identifier(.bcp47) }) {
                return exact
            }
            if let lang = Locale.current.language.languageCode,
               let sameLang = installed.first(where: { $0.language.languageCode == lang }) {
                return sameLang
            }
            return exact
        }
        if let lang = Locale.current.language.languageCode,
           let sameLang = installed.first(where: { $0.language.languageCode == lang }) {
            return sameLang
        }
        return await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: "en-US"))
    }

    static func run(_ cfg: Speech.Config) async -> Int32 {
        guard SpeechTranscriber.isAvailable else {
            Speech.emit(["t": "unavailable", "reason": "SpeechTranscriber is unavailable on this Mac"])
            return 2
        }
        guard let locale = await resolveLocale(cfg.locale) else {
            Speech.emit(["t": "unavailable", "reason": "Requested locale is not supported by SpeechTranscriber"])
            return 2
        }

        let transcriber = SpeechTranscriber(
            locale: locale,
            transcriptionOptions: [],
            reportingOptions: [.volatileResults, .fastResults],
            attributeOptions: []
        )
        let status = await AssetInventory.status(forModules: [transcriber])
        guard status == .installed else {
            let reason: String
            switch status {
            case .unsupported: reason = "SpeechTranscriber assets are unsupported on this Mac"
            case .downloading: reason = "SpeechTranscriber assets are still downloading"
            case .supported: reason = "SpeechTranscriber assets are not installed yet"
            case .installed: reason = ""
            @unknown default: reason = "SpeechTranscriber assets are unavailable"
            }
            Speech.emit(["t": "unavailable", "reason": reason, "locale": locale.identifier])
            return 2
        }

        if cfg.checkOnly {
            Speech.emit(["t": "ready", "available": true, "locale": locale.identifier])
            return 0
        }

        let sourceFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!
        let targetFormat = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber], considering: sourceFormat) ?? sourceFormat

        let analyzer = SpeechAnalyzer(modules: [transcriber])
        do {
            try await analyzer.prepareToAnalyze(in: targetFormat)
        } catch {
            Speech.emit(["t": "error", "text": "SpeechAnalyzer failed to prepare: \(error.localizedDescription)"])
            return 1
        }

        let (stream, continuation) = AsyncStream<AnalyzerInput>.makeStream()
        let feeder = AudioFeeder(sourceFormat: sourceFormat, targetFormat: targetFormat, continuation: continuation)

        let readerTask = Task {
            do {
                for try await result in transcriber.results {
                    let text = String(result.text.characters).trimmingCharacters(in: .whitespacesAndNewlines)
                    if !text.isEmpty {
                        Speech.emit([
                            "t": result.isFinal ? "final" : "partial",
                            "text": text,
                            "at": ProcessInfo.processInfo.systemUptime,
                        ])
                    }
                }
            } catch {
                Speech.emit(["t": "error", "text": "SpeechTranscriber stream ended: \(error.localizedDescription)"])
            }
        }

        if cfg.useStdin {
            Speech.emit(["t": "ready", "locale": locale.identifier])
            DispatchQueue.global(qos: .userInitiated).async {
                feeder.pumpStdin()
            }
        } else {
            guard feeder.startCapture(microphone: cfg.microphone) else {
                continuation.finish()
                readerTask.cancel()
                Speech.emit(["t": "error", "text": "Could not open microphone for SpeechAnalyzer"])
                return 1
            }
            Speech.emit(["t": "ready", "locale": locale.identifier])
        }

        do {
            _ = try await analyzer.analyzeSequence(stream)
            try await analyzer.finalizeAndFinishThroughEndOfInput()
            await readerTask.value
            feeder.stop()
            return feeder.hadError ? 1 : 0
        } catch {
            feeder.stop()
            readerTask.cancel()
            Speech.emit(["t": "error", "text": "SpeechAnalyzer failed: \(error.localizedDescription)"])
            return 1
        }
    }
}

@available(macOS 26.0, *)
private final class AudioFeeder: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate, @unchecked Sendable {
    private let sourceFormat: AVAudioFormat
    private let targetFormat: AVAudioFormat
    private let converter: AVAudioConverter?
    private let continuation: AsyncStream<AnalyzerInput>.Continuation
    private let session = AVCaptureSession()
    private let output = AVCaptureAudioDataOutput()
    private let control = DispatchQueue(label: "speech.control")
    private var microphoneName = ""
    private var device: AVCaptureDevice?
    private var input: AVCaptureDeviceInput?
    private var observers: [NSObjectProtocol] = []
    private var failed = false
    private var stopped = false
    private var lastRuntimeError = 0.0
    private var runtimeRetries = 0

    var hadError: Bool { control.sync { failed } }

    init(sourceFormat: AVAudioFormat, targetFormat: AVAudioFormat, continuation: AsyncStream<AnalyzerInput>.Continuation) {
        self.sourceFormat = sourceFormat
        self.targetFormat = targetFormat
        self.converter = (sourceFormat == targetFormat) ? nil : AVAudioConverter(from: sourceFormat, to: targetFormat)
        self.continuation = continuation
        super.init()
    }

    func startCapture(microphone: String) -> Bool {
        return control.sync {
            guard !stopped else { return false }
            microphoneName = microphone
            output.audioSettings = [
                AVFormatIDKey: kAudioFormatLinearPCM,
                AVSampleRateKey: 16000,
                AVNumberOfChannelsKey: 1,
                AVLinearPCMBitDepthKey: 16,
                AVLinearPCMIsFloatKey: false,
                AVLinearPCMIsBigEndianKey: false,
                AVLinearPCMIsNonInterleaved: false,
            ]
            output.setSampleBufferDelegate(self, queue: DispatchQueue(label: "speech.mic"))
            guard session.canAddOutput(output) else { return false }
            session.addOutput(output)

            let center = NotificationCenter.default
            observers.append(center.addObserver(forName: AVCaptureDevice.wasDisconnectedNotification, object: nil, queue: nil) { [weak self] n in
                let dead = (n.object as? AVCaptureDevice)?.uniqueID
                self?.control.async {
                    guard let self, !self.stopped else { return }
                    if let dead, let current = self.device?.uniqueID, dead != current { return }
                    if !self.rebind(excluding: dead) { self.finishWithError("Microphone disconnected.") }
                }
            })
            observers.append(center.addObserver(forName: AVCaptureSession.runtimeErrorNotification, object: session, queue: nil) { [weak self] _ in
                self?.control.async {
                    guard let self, !self.stopped else { return }
                    let now = ProcessInfo.processInfo.systemUptime
                    if now - self.lastRuntimeError < 1.0 {
                        self.runtimeRetries += 1
                        if self.runtimeRetries > 3 {
                            self.finishWithError("Microphone capture failed repeatedly.")
                        }
                        return
                    }
                    self.lastRuntimeError = now
                    self.runtimeRetries = 0
                    if !self.rebind() { self.finishWithError("Microphone capture stopped after a runtime error.") }
                }
            })
            observers.append(center.addObserver(forName: AVCaptureSession.wasInterruptedNotification, object: session, queue: nil) { [weak self] _ in
                self?.control.async {
                    guard let self, !self.stopped else { return }
                    let dead = self.device?.isConnected == false ? self.device?.uniqueID : nil
                    if !self.rebind(excluding: dead) { self.finishWithError("Microphone capture was interrupted.") }
                }
            })

            guard rebind() else {
                for obs in observers { center.removeObserver(obs) }
                observers.removeAll()
                return false
            }
            return true
        }
    }

    private func rebind(excluding deadID: String? = nil) -> Bool {
        guard !stopped,
              let next = Mic.pickDevice(named: microphoneName, excluding: deadID),
              let nextInput = try? AVCaptureDeviceInput(device: next)
        else { return false }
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

    private func finishWithError(_ reason: String) {
        guard !failed else { return }
        failed = true
        Speech.emit(["t": "error", "text": reason])
        if session.isRunning { session.stopRunning() }
        continuation.finish()
    }

    func stop() {
        control.sync {
            stopped = true
            let center = NotificationCenter.default
            for obs in observers {
                center.removeObserver(obs)
            }
            observers.removeAll()
            if session.isRunning {
                session.stopRunning()
            }
        }
    }

    func pumpStdin() {
        let chunkFrames = 1024
        let chunkBytes = chunkFrames * 2
        var raw = [UInt8](repeating: 0, count: chunkBytes)
        while true {
            var filled = 0
            while filled < chunkBytes {
                let n = raw.withUnsafeMutableBytes { buf in
                    read(0, buf.baseAddress! + filled, chunkBytes - filled)
                }
                if n < 0 && errno == EINTR { continue }
                if n <= 0 { break }
                filled += n
            }
            let frameCount = filled / 2
            if frameCount > 0 {
                yieldPCMBytes(raw, byteCount: frameCount * 2)
            }
            if filled < chunkBytes {
                break
            }
        }
        continuation.finish()
    }

    private func yieldPCMBytes(_ bytes: [UInt8], byteCount: Int) {
        let frames = AVAudioFrameCount(byteCount / 2)
        guard frames > 0, let src = AVAudioPCMBuffer(pcmFormat: sourceFormat, frameCapacity: frames) else { return }
        src.frameLength = frames
        if let dst = src.int16ChannelData?[0] {
            bytes.withUnsafeBytes { raw in
                if let base = raw.baseAddress {
                    memcpy(dst, base, byteCount)
                }
            }
        }
        if let converter {
            let ratio = targetFormat.sampleRate / sourceFormat.sampleRate
            let outCapacity = max(1, AVAudioFrameCount(ceil(Double(frames) * ratio)) + 16)
            guard let converted = AVAudioPCMBuffer(pcmFormat: targetFormat, frameCapacity: outCapacity) else { return }
            var provided = false
            var err: NSError?
            let status = converter.convert(to: converted, error: &err) { _, outStatus in
                if provided {
                    outStatus.pointee = .noDataNow
                    return nil
                }
                provided = true
                outStatus.pointee = .haveData
                return src
            }
            if status != .error && converted.frameLength > 0 {
                continuation.yield(AnalyzerInput(buffer: converted))
            }
        } else {
            continuation.yield(AnalyzerInput(buffer: src))
        }
    }

    func captureOutput(_: AVCaptureOutput, didOutput sample: CMSampleBuffer, from _: AVCaptureConnection) {
        guard let block = CMSampleBufferGetDataBuffer(sample) else { return }
        let length = CMBlockBufferGetDataLength(block)
        guard length > 0 else { return }
        var data = [UInt8](repeating: 0, count: length)
        CMBlockBufferCopyDataBytes(block, atOffset: 0, dataLength: length, destination: &data)
        yieldPCMBytes(data, byteCount: length)
    }
}
#endif
