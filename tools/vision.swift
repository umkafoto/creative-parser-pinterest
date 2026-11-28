// Распознавание на кадрах встроенным macOS Vision (локально, без сети): текст, лица, фигуры людей.
//   swiftc -O tools/vision.swift -o work/bin/vision   (собирается автоматически из pipeline/vision.py)
//   vision [--people] <кадр.jpg> ...
// По строке JSON на кадр: {"f": путь, "t": [[текст, уверенность, x, y, w, h]], "faces": [[x, y, w, h]], "people": [[x, y, w, h]]}
// Координаты — доли кадра, y от верха. faces/people — только с --people.
import Foundation
import Vision

var args = Array(CommandLine.arguments.dropFirst())
let people = args.first == "--people"
if people { args.removeFirst() }

let text = VNRecognizeTextRequest()
text.recognitionLevel = .accurate
text.usesLanguageCorrection = false
text.recognitionLanguages = ["ru-RU", "en-US"]
let faces = VNDetectFaceRectanglesRequest()
let humans = VNDetectHumanRectanglesRequest()
humans.upperBodyOnly = false

func box(_ b: CGRect) -> [Double] { [Double(b.minX), Double(1 - b.maxY), Double(b.width), Double(b.height)] }

for path in args {
    var line: [String: Any] = ["f": path]
    let handler = VNImageRequestHandler(url: URL(fileURLWithPath: path), options: [:])
    let reqs: [VNRequest] = people ? [text, faces, humans] : [text]
    if (try? handler.perform(reqs)) != nil {
        line["t"] = (text.results ?? []).compactMap { o -> [Any]? in
            guard let c = o.topCandidates(1).first else { return nil }
            return [c.string, Double(c.confidence)] + box(o.boundingBox)
        }
        if people {
            line["faces"] = (faces.results ?? []).map { box($0.boundingBox) }
            line["people"] = (humans.results ?? []).filter { $0.confidence > 0.3 }.map { box($0.boundingBox) }
        }
    } else {
        line["t"] = []
    }
    if let d = try? JSONSerialization.data(withJSONObject: line), let s = String(data: d, encoding: .utf8) {
        print(s)
        fflush(stdout)
    }
}
