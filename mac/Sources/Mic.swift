import AVFoundation

/// "Softfall --mic NAME" writes the microphone to stdout as 16 kHz mono. The brain's ears run it, so the permission stays with the app.
final class Mic: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate {
    static func all() -> [AVCaptureDevice] {
        AVCaptureDevice.DiscoverySession(deviceTypes: [.microphone, .external], mediaType: .audio, position: .unspecified).devices
    }

    static func run(_ name: String) -> Never {
        let session = AVCaptureSession(), mic = Mic(), out = AVCaptureAudioDataOutput()
        guard let device = name.isEmpty ? AVCaptureDevice.default(for: .audio) : all().first(where: { $0.uniqueID == name }),
              let input = try? AVCaptureDeviceInput(device: device) else { exit(1) }
        out.audioSettings = [AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 16000, AVNumberOfChannelsKey: 1, AVLinearPCMBitDepthKey: 16,
                             AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false, AVLinearPCMIsNonInterleaved: false]
        out.setSampleBufferDelegate(mic, queue: DispatchQueue(label: "mic"))
        session.addInput(input)
        session.addOutput(out)
        session.startRunning()
        withExtendedLifetime((session, mic)) { dispatchMain() }
    }

    func captureOutput(_: AVCaptureOutput, didOutput sample: CMSampleBuffer, from _: AVCaptureConnection) {
        guard let block = CMSampleBufferGetDataBuffer(sample) else { return }
        var data = [UInt8](repeating: 0, count: CMBlockBufferGetDataLength(block))
        CMBlockBufferCopyDataBytes(block, atOffset: 0, dataLength: data.count, destination: &data)
        var sent = 0
        while sent < data.count {
            let n = data.withUnsafeBytes { write(1, $0.baseAddress! + sent, data.count - sent) }
            if n <= 0 { exit(0) }
            sent += n
        }
    }
}
