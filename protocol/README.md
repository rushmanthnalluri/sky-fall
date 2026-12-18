# Surface protocol

The Python parent passes a per-session local cancel event to the Windows child and communicates through inherited anonymous pipes. Each block has a little-endian u32 length. Requests are JSON up to 64 KiB. Responses are JSON plus an optional JPEG block, each limited to 16 MiB on the parent. Both ends check session and sequence.

Observations contain physical bounds, local element coordinates, a salted full observation stamp, a draft-context fingerprint, node metadata and image availability. A dispatch consumes the last grant. Semantic operations use a nonzero UIA ID. Spatial operations use a six-integer array holding x, y, second x or horizontal wheel, second y or vertical wheel, button index and count. Only masked images can be returned. Holds are measured in milliseconds. A cancel event lets input loops release a held button independently of model and capture latency. The parent also enforces a process timeout.

The schema documents the request. Deserialization and validation are handwritten in Rust and Python.
