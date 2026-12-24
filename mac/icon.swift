import AppKit

// Draws the app icon: the orb on its dark ground. usage: icon FOLDER.iconset
let folder = CommandLine.arguments[1]
for (size, name) in [(16, "16x16"), (32, "16x16@2x"), (32, "32x32"), (64, "32x32@2x"), (128, "128x128"), (256, "128x128@2x"), (256, "256x256"), (512, "256x256@2x"), (512, "512x512"), (1024, "512x512@2x")] {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    let cg = NSGraphicsContext(bitmapImageRep: rep)!.cgContext, s = CGFloat(size) / 1024
    cg.scaleBy(x: s, y: s)
    cg.addPath(CGPath(roundedRect: CGRect(x: 100, y: 100, width: 824, height: 824), cornerWidth: 186, cornerHeight: 186, transform: nil))
    cg.setFillColor(CGColor(red: 0.078, green: 0.082, blue: 0.106, alpha: 1))
    cg.fillPath()
    func disc(_ x: CGFloat, _ y: CGFloat, _ r: CGFloat, _ a: CGFloat, _ c: (CGFloat, CGFloat, CGFloat) = (0.56, 0.85, 1)) {
        cg.setFillColor(CGColor(red: c.0, green: c.1, blue: c.2, alpha: a))
        cg.fillEllipse(in: CGRect(x: x - r, y: y - r, width: 2 * r, height: 2 * r))
    }
    disc(512, 512, 330, 0.08)
    disc(512, 512, 280, 0.13)
    disc(512, 512, 232, 0.95, (0.07, 0.08, 0.11))
    disc(512, 512, 216, 0.30)
    disc(560, 564, 112, 0.96)
    try! rep.representation(using: .png, properties: [:])!.write(to: URL(filePath: "\(folder)/icon_\(name).png"))
}
