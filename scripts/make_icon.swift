// 生成 App 图标：深色圆角方块 + 红色录制圆点。用法：swift make_icon.swift <输出 iconset 目录>
import AppKit

let sizes: [(Int, Int)] = [
    (16, 1), (16, 2), (32, 1), (32, 2), (128, 1), (128, 2), (256, 1), (256, 2), (512, 1), (512, 2),
]

func renderPNG(pixels: Int) -> Data {
    let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8,
        samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
        bytesPerRow: 0, bitsPerPixel: 0
    )!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let ctx = NSGraphicsContext.current!.cgContext
    let scale = CGFloat(pixels) / 1024.0
    ctx.scaleBy(x: scale, y: scale)
    ctx.setAllowsAntialiasing(true)
    ctx.setShouldAntialias(true)

    // 圆角底板（macOS 图标留出边距）
    let plate = CGRect(x: 92, y: 92, width: 840, height: 840)
    let platePath = NSBezierPath(roundedRect: plate, xRadius: 190, yRadius: 190)
    let gradient = NSGradient(
        starting: NSColor(calibratedRed: 0.20, green: 0.20, blue: 0.23, alpha: 1.0),
        ending: NSColor(calibratedRed: 0.06, green: 0.06, blue: 0.08, alpha: 1.0)
    )!
    gradient.draw(in: platePath, angle: -90)
    NSColor(calibratedWhite: 1.0, alpha: 0.10).setStroke()
    platePath.lineWidth = 8
    platePath.stroke()

    // 外圈细环
    let ringRect = CGRect(x: 232, y: 232, width: 560, height: 560)
    let ring = NSBezierPath(ovalIn: ringRect)
    NSColor(calibratedWhite: 1.0, alpha: 0.22).setStroke()
    ring.lineWidth = 18
    ring.stroke()

    // 红色录制圆点（带柔和阴影）
    let cg = ctx
    cg.saveGState()
    cg.setShadow(offset: .zero, blur: 70, color: NSColor(calibratedRed: 0.94, green: 0.27, blue: 0.27, alpha: 0.55).cgColor)
    let dotRect = CGRect(x: 332, y: 332, width: 360, height: 360)
    cg.setFillColor(NSColor(calibratedRed: 0.94, green: 0.27, blue: 0.27, alpha: 1.0).cgColor)
    cg.fillEllipse(in: dotRect)
    cg.restoreGState()

    // 圆点高光渐变
    let dotPath = NSBezierPath(ovalIn: dotRect)
    let dotGrad = NSGradient(
        starting: NSColor(calibratedRed: 1.0, green: 0.45, blue: 0.42, alpha: 0.85),
        ending: NSColor(calibratedRed: 0.86, green: 0.14, blue: 0.18, alpha: 0.85)
    )!
    dotGrad.draw(in: dotPath, angle: -75)

    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])!
}

guard CommandLine.arguments.count > 1 else {
    fputs("用法：swift make_icon.swift <iconset 目录>\n", stderr)
    exit(1)
}
let outDir = URL(fileURLWithPath: CommandLine.arguments[1])
try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
for (base, scale) in sizes {
    let px = base * scale
    let name = scale == 1 ? "icon_\(base)x\(base).png" : "icon_\(base)x\(base)@2x.png"
    try renderPNG(pixels: px).write(to: outDir.appendingPathComponent(name))
}
print("图标 PNG 已生成：\(outDir.path)")
