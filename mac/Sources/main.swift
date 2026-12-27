import AppKit

setvbuf(stdout, nil, _IOLBF, 0)
if CommandLine.arguments.count > 1, CommandLine.arguments[1] == "--mic" {
    Mic.run(CommandLine.arguments.count > 2 ? CommandLine.arguments[2] : "")
}
if CommandLine.arguments.count > 1, CommandLine.arguments[1] == "--speech" {
    Speech.run(Array(CommandLine.arguments.dropFirst(2)))
}
let app = NSApplication.shared
if CommandLine.arguments.count > 2, CommandLine.arguments[1] == "--pictures" {
    app.setActivationPolicy(.prohibited)
    DispatchQueue.main.async { Pictures.take(CommandLine.arguments[2]) }
    app.run()
}
if CommandLine.arguments.count > 2, CommandLine.arguments[1] == "--rehearse" {
    app.setActivationPolicy(.prohibited)
    DispatchQueue.main.async { Rehearsal.run(CommandLine.arguments[2], still: CommandLine.arguments.last == "still") }
    app.run()
}
let softfall = Softfall()
app.delegate = softfall
app.setActivationPolicy(.regular)
app.run()
