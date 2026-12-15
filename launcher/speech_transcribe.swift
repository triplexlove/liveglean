// Apple 系统离线语音转写助手（macOS 26+）。
// 用法：speech_transcribe <音频文件> <输出 JSON>
// 输出：{"engine":"apple-speech","duration":秒,"segments":[{"start":秒,"end":秒,"text":"..."}]}
import AVFoundation
import CoreMedia
import Foundation
import Speech

struct Segment: Codable {
    let start: Double
    let end: Double
    let text: String
}

struct Output: Codable {
    let engine: String
    let duration: Double
    let segments: [Segment]
}

@main
struct SpeechTranscribe {
    static func main() async {
        let args = CommandLine.arguments
        guard args.count >= 3 else {
            FileHandle.standardError.write("用法：speech_transcribe <音频文件> <输出 JSON>\n".data(using: .utf8)!)
            exit(2)
        }
        let audioURL = URL(fileURLWithPath: args[1])
        let outURL = URL(fileURLWithPath: args[2])
        setvbuf(stdout, nil, _IONBF, 0)
        do {
            let file = try AVAudioFile(forReading: audioURL)
            let duration = Double(file.length) / file.processingFormat.sampleRate
            let transcriber = SpeechTranscriber(
                locale: Locale(identifier: "zh-CN"),
                transcriptionOptions: [],
                reportingOptions: [],
                attributeOptions: [.audioTimeRange]
            )
            let analyzer = SpeechAnalyzer(modules: [transcriber])
            try await analyzer.start(inputAudioFile: file, finishAfterFile: true)
            var segments: [Segment] = []
            for try await result in transcriber.results {
                let text = String(result.text.characters).trimmingCharacters(in: .whitespacesAndNewlines)
                guard !text.isEmpty else { continue }
                let end = CMTimeGetSeconds(result.range.end)
                segments.append(
                    Segment(
                        start: CMTimeGetSeconds(result.range.start),
                        end: end,
                        text: text
                    )
                )
                if duration > 0 {
                    let line = String(format: "PROGRESS %.2f %.2f\n", end, duration)
                    FileHandle.standardOutput.write(line.data(using: .utf8)!)
                }
            }
            try? await analyzer.finalizeAndFinishThroughEndOfInput()
            let data = try JSONEncoder().encode(Output(engine: "apple-speech", duration: duration, segments: segments))
            try data.write(to: outURL, options: .atomic)
            print("segments=\(segments.count) duration=\(String(format: "%.1f", duration))s")
        } catch {
            FileHandle.standardError.write("ERROR: \(error)\n".data(using: .utf8)!)
            exit(1)
        }
    }
}
