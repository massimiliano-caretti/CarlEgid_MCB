# CarlEgid's persistent Julia session (engine/julia/session.py): one process per chat, so packages are compiled once
# and the variables, functions and loaded data stay between the calls.
#
# Protocol (stdin / stdout of this process, stderr merged into stdout by the caller):
#   request   a line "@@CARLEGID_CODE@@ <n>" followed by exactly n bytes of UTF-8 code
#   reply     whatever the code prints, then one line "@@CarlEgid@@<tag>{json}" with
#             {"ok": bool, "result": text | null, "error": text | null, "seconds": float}
#             <tag>: the random tag of the session in the variable CARLEGID_JULIA_REPLY_TAG (removed from ENV before
#             any user code runs); without it the kernel refuses to start (review 2026-10-29)
# The code runs in Main with the REPL's soft scope (loops can assign globals as in the REPL); a trailing ";" hides the
# value, as in the REPL. Revise is loaded when CARLEGID_JULIA_REVISE=1 and it is installed (edited files reload).
# ARGS[1]: the folder the session starts in.
# Everything of the kernel lives in the module CarlEgidKernel: the user's code runs in Main, where names such as
# `reply`, `shown` or `MARKER` stay free for the user (a kernel constant in Main would make `reply = 1` an error).

module CarlEgidKernel

const MARKER = "@@CarlEgid@@"
const REPLY_TAG_ENV = "CARLEGID_JULIA_REPLY_TAG"
const REPLY_MARKER = Ref("")       # MARKER * the session's tag, set by serve (review 2026-10-29)
const CODE_HEADER = "@@CARLEGID_CODE@@"
const MAX_RESULT_CHARS = 20_000

function json_string(text::AbstractString)
    io = IOBuffer()
    write(io, '"')
    for char in text
        if char == '"'
            write(io, "\\\"")
        elseif char == '\\'
            write(io, "\\\\")
        elseif char == '\n'
            write(io, "\\n")
        elseif char == '\r'
            write(io, "\\r")
        elseif char == '\t'
            write(io, "\\t")
        elseif char < ' '
            write(io, "\\u", string(UInt16(char), base = 16, pad = 4))
        else
            write(io, char)
        end
    end
    write(io, '"')
    return String(take!(io))
end

json_value(value) = value === nothing ? "null" : json_string(value)

function reply(ok::Bool, result, error, seconds::Float64)
    flush(stdout)
    flush(stderr)
    println(stdout, REPLY_MARKER[], "{\"ok\":", ok ? "true" : "false", ",\"result\":", json_value(result), ",\"error\":",
            json_value(error), ",\"seconds\":", round(seconds; digits = 4), "}")
    flush(stdout)
end

function shown(value)
    text = sprint(io -> show(IOContext(io, :limit => true, :displaysize => (40, 120)), MIME("text/plain"), value))
    return length(text) > MAX_RESULT_CHARS ? first(text, MAX_RESULT_CHARS) * "\n[... truncated]" : text
end

function short_error(err, backtrace)
    # the error raised by the code itself, and its frames down to the session's top level (the frames of the loader
    # and of this kernel below it are of no use to the model)
    err isa LoadError && (err = err.error)
    frames = stacktrace(backtrace)
    last = findfirst(frame -> string(frame.file) == "julia_session" && frame.func == Symbol("top-level scope"), frames)
    keep = frames[1:(last === nothing ? min(length(frames), 12) : last)]
    return sprint(io -> showerror(IOContext(io, :limit => true), err, keep[1:min(end, 16)]))
end

# Sandboxed: the user's depot is read-only, compiled caches go to a private depot of the chat (engine/julia/scripts.py)
function use_writable_depot()
    first = isempty(DEPOT_PATH) ? "" : DEPOT_PATH[1]
    writable = try
        mkpath(joinpath(first, "logs")); touch(joinpath(first, "logs", ".carlegid_probe")); true
    catch
        false
    end
    if !writable
        overlay = joinpath(get(ENV, "CARLEGID_SCRATCH", tempdir()), "julia_depot")
        mkpath(overlay); pushfirst!(DEPOT_PATH, overlay)
        ENV["JULIA_DEPOT_PATH"] = join(DEPOT_PATH, Sys.iswindows() ? ";" : ":")
    end
end

function load_revise()
    get(ENV, "CARLEGID_JULIA_REVISE", "0") == "1" && Base.find_package("Revise") !== nothing || return
    try
        @eval Main using Revise
    catch err
        println(stderr, "Revise not loaded: ", sprint(showerror, err))
    end
end

# The REPL's soft scope for the user's code (identity when the REPL standard library is not available)
function soft_scope()
    try
        @eval Main import REPL
        return Base.invokelatest(getproperty, Main, :REPL).softscope   # bound after this function was compiled
    catch
        return identity
    end
end

function serve(args)
    tag = pop!(ENV, REPLY_TAG_ENV, "")
    if !occursin(r"^[0-9a-f]{16,}$", tag)
        println(stderr, "CarlEgid Julia kernel: no valid reply tag in ", REPLY_TAG_ENV, ": not started")
        exit(2)
    end
    REPLY_MARKER[] = MARKER * tag
    use_writable_depot()
    load_revise()
    softscope = soft_scope()
    isempty(args) || cd(args[1])
    reply(true, "ready", nothing, 0.0)
    while true
        header = readline(stdin)
        if isempty(header) && eof(stdin)
            break
        end
        startswith(header, CODE_HEADER) || continue
        size = parse(Int, strip(header[length(CODE_HEADER) + 1:end]))
        code = String(read(stdin, size))
        # the latest world: the request sees the methods earlier requests defined (e.g. a `Base.show` for a new type)
        Base.invokelatest(run_request, softscope, code)
    end
end

function run_request(softscope, code::String)
    started = time()
    try
        value = Base.include_string(softscope, Main, code, "julia_session")
        hidden = endswith(rstrip(code), ";") || value === nothing
        reply(true, hidden ? nothing : shown(value), nothing, time() - started)
    catch err
        reply(false, nothing, short_error(err, catch_backtrace()), time() - started)
    end
end

end # module CarlEgidKernel

CarlEgidKernel.serve(ARGS)
