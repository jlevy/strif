---
type: is
id: is-01maj5hwfe2xxar42gtd6wtcmt
title: "mkdir_lock on Linux SMB: SIGKILL can leak a server handle and leave the free lock unavailable (.__smb* placeholder)"
kind: bug
status: closed
priority: 2
version: 9
delegate: claude-code@vm
labels: []
dependencies: []
hold: null
hold_until: null
created_at: 2026-12-23T19:20:22.254Z
updated_at: 2026-12-24T01:05:54.847Z
started_at: 2026-12-23T19:28:15.423Z
closed_at: 2026-12-24T01:05:54.846Z
close_reason: "Fixed on PR 24 (2717f21, 4af59ae, 1249d62); CI green at 58e6850 and on PR 25 at 9c6eb3c. Real SMB in a VM: 772 random kills with no blocked lock, leaked handle recovered 2/2, phantom directory recovered 2/2. The bug check printed NOT TESTED on the GitHub runner, so run it on a machine where the bugs occur before a release. Remaining rare cases are in strif-ictz."
resolution: null
duplicate_of: null
---
CI SMB job at da60c44 (lock code c822e72): after the kill test, <lock>/ held only .__smb0016 and every acquire timed out. Kernel log: 'Close cancelled mid failed rc:-9'. Likely cause: the killed process's open handle was never closed on the server, so the delete stays pending until the SMB session ends. VM test with a handle held open: unlink and rename of the placeholder give ENOENT, rmdir ENOTEMPTY; renaming <lock> works only from another SMB session and is unsafe (it could move a successor's live lock). So no safe protocol fix is known. No overlap. Documented under Operational Boundaries on PR #25. Possible improvement: name this state in LockTimeoutError.

## Notes

Fixed on PR 24 (2717f21, 4af59ae); standalone reproduction on PR 25 (1be5847, devtools/netfs/smb_client_bugs.py). Reviewed. Closing once CI is green on both. The inspection and release code in mkdir_locking.py is free to edit again; strif-ictz is next there (I am taking it).
[Antigravity macOS/Windows/SMB CI triage on 4af59ae (runs 51469390781 & 51469390744)]:
1. macOS SIGSEGV (exit 139, reproduced locally on macOS arm64): test_sticky_parent_reclaim_fails_closed_when_own_uid_equals_linux_overflowuid patches sys.platform='linux'; _remember_smb_record() -> _is_linux_smb_filesystem() -> _linux_statfs_magic() then calls macOS libc.statfs() into ctypes.create_string_buffer(256), overflowing the heap by 1,912 bytes (macOS struct statfs is 2,168 bytes). Fix: guard _linux_statfs_magic() against non-Linux real host (or size >= 2168 + catch TypeError for Windows CDLL(None)) and don't call real libc.statfs when sys.platform is mocked.
2. Windows CI failures (3.11 & 3.14): (a) _replace_phantom_locktmp() at line 2085 calls os.utime(..., follow_symlinks=False) which raises NotImplementedError on Windows when tests patch _is_linux_smb_filesystem=_always_true; (b) test_linux_smb_phantom_locktmp_is_replaced uses 'phantom'*32 + '.lock' (229 chars), blowing past Windows MAX_PATH (260) -> WinError 3; (c) test_linux_smb_release_survives_missing_file_errors_between_refusals hits ctypes.CDLL(None) TypeError on Windows.
3. Live Loopback SMB 3.0 failure (run 51469390744): sigkill-stress FAIL holds=99 kills=49 overlaps=0 error=PermissionError [Errno 13] publishing stage dir to /mnt/smbb/smbtest/strif-sigkill-*.lock.
Holding local edits to mkdir_locking.py while claude-code@vm owns strif-kgfa + strif-ictz; ping if you want Antigravity to fix (1)+(2) directly.
