// Draws the app icon (1024x1024 PNG) on Apple's icon grid: a night sky, a crescent moon, and one window with the light on.
// Run by build.sh: Icon <out.png>
import AppKit
import SwiftUI

func rgb(_ hex: UInt32) -> Color {
    Color(red: Double(hex >> 16 & 0xFF) / 255, green: Double(hex >> 8 & 0xFF) / 255, blue: Double(hex & 0xFF) / 255)
}

struct AppIcon: View {
    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 185, style: .continuous)
        ZStack {
            shape.fill(LinearGradient(colors: [rgb(0x131B38), rgb(0x2A3F80), rgb(0x5168AE)], startPoint: .top, endPoint: .bottom))
            Circle().fill(rgb(0xF6D08A)).frame(width: 300, height: 300)
                .overlay(Circle().fill(.black).frame(width: 262, height: 262).offset(x: 84, y: -52).blendMode(.destinationOut))
                .compositingGroup()
                .offset(x: -130, y: -150)
            // Two office blocks along the bottom, with one window lit.
            HStack(alignment: .bottom, spacing: 34) {
                windows(columns: 3, rows: 3, lit: 4)
                windows(columns: 3, rows: 5, lit: nil)
            }
            .offset(x: 40, y: 190)
        }
        .frame(width: 824, height: 824)
        .clipShape(shape)
        .overlay(shape.strokeBorder(.white.opacity(0.14), lineWidth: 4))
        .shadow(color: .black.opacity(0.3), radius: 18, y: 10)
        .frame(width: 1024, height: 1024)
    }

    func windows(columns: Int, rows: Int, lit: Int?) -> some View {
        VStack(spacing: 26) {
            ForEach(0..<rows, id: \.self) { row in
                HStack(spacing: 26) {
                    ForEach(0..<columns, id: \.self) { column in
                        let on = row * columns + column == lit
                        RoundedRectangle(cornerRadius: 9).fill(on ? rgb(0xF6D08A) : rgb(0x2C3A6B)).frame(width: 52, height: 62)
                            .shadow(color: on ? rgb(0xF6D08A).opacity(0.9) : .clear, radius: 26)
                    }
                }
            }
        }
        .padding(38)
        .padding(.bottom, 200)
        .background(rgb(0x0E1530))
        .clipShape(RoundedRectangle(cornerRadius: 22))
        .offset(y: 200)
    }
}

@main
enum Main {
    @MainActor static func main() throws {
        let renderer = ImageRenderer(content: AppIcon())
        guard let image = renderer.cgImage, let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
        else { fatalError("couldn't draw the icon") }
        try png.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
    }
}
