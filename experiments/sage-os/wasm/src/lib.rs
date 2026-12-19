//! sage-core in a browser tab, with no server: the page keeps the journal (a file the
//! person owns, in Quila's case) and asks the core what each input causes.
//!
//! `sage_call` takes one JSON request and returns one JSON answer: `sage_core::call`,
//! which lists the requests.

pub use sage_core::call;

/// Room for a request of `len` bytes; the page writes it there, then calls `sage_call`.
#[unsafe(no_mangle)]
pub extern "C" fn sage_alloc(len: usize) -> *mut u8 {
    let mut buffer = Vec::<u8>::with_capacity(len);
    let pointer = buffer.as_mut_ptr();
    std::mem::forget(buffer);
    pointer
}

/// Frees what `sage_alloc` or `sage_call` handed out.
///
/// # Safety
/// `pointer` and `len` must come from `sage_alloc` or `sage_call`, once.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn sage_free(pointer: *mut u8, len: usize) {
    drop(unsafe { Vec::from_raw_parts(pointer, len, len) });
}

/// Answers the request at `pointer` (`len` bytes, which this call frees). Returns the answer's
/// pointer in the high 32 bits and its length in the low 32; free it with `sage_free`.
///
/// # Safety
/// `pointer` and `len` must come from `sage_alloc`, filled with the request.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn sage_call(pointer: *mut u8, len: usize) -> u64 {
    let request = unsafe { Vec::from_raw_parts(pointer, len, len) };
    let mut answer = call(&request).into_bytes();
    answer.shrink_to_fit();
    let (at, size) = (answer.as_mut_ptr() as u64, answer.len() as u64);
    std::mem::forget(answer);
    at << 32 | size
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{Value, json};

    fn ask(request: Value) -> Value {
        serde_json::from_str(&call(request.to_string().as_bytes())).unwrap()
    }

    #[test]
    fn a_page_can_run_a_turn_with_no_server() {
        let policy = json!({"owners": ["tab"]});
        let hello = json!({"op": "step", "policy": policy, "now": 0, "input": {"kind": "hello", "device": "tab", "manifest": {}}});
        let mut journal: Vec<Value> = ask(hello)["facts"].as_array().unwrap().clone();
        let message = json!({"op": "step", "policy": policy, "journal": journal, "now": 1,
                             "input": {"kind": "message", "device": "tab", "conversation": "notebook", "id": "1", "text": "Plan my day"}});
        journal.extend(ask(message)["facts"].as_array().unwrap().clone());
        let prompt = ask(
            json!({"op": "compile", "policy": policy, "journal": journal, "turn": 3, "persona": "You are Sage."}),
        );
        assert_eq!(
            prompt["prompt"]["messages"][0]["content"],
            "[1970-01-01 00:00 tab] Plan my day"
        );
        assert!(call(b"nonsense").starts_with(r#"{"refused":{"code":"invalid","#));
    }
}
