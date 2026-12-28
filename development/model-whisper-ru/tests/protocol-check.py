# The wire between the shim and the child, exercised from the shim's side.
#
#   python tests/protocol-check.py                 run every case
#   python tests/protocol-check.py --take quiet    use another recording
#
# WHY THIS EXISTS. --wav opens the backend and calls Recognise inside the child;
# the pipe takes no part in it at all. In the game the shim lives inside
# SkyrimVR.exe, raises the child as a process of its own and speaks to it in
# frames - a header of sixteen bytes, Hello first, exactly one Reply per Request,
# an exit code for every way of ending. None of that had ever been executed by
# anything until this script was written.
#
# A fault in the frame stream looks, from inside a headset, like nothing
# happening: the shim waits for an answer and the child waits for a frame it can
# recognise. There is no line to read and no way to tell the two apart. Here the
# same fault is a failed case with a name.
#
# This is the shim's side ONLY. How the shim itself raises the child from inside
# the game, the microphone and the path to a subscriber stay for the game run.
#
# Every path comes out of config/build.json and this file's own location, so the
# script is true on any machine that has the module.
import argparse
import array
from contextlib import contextmanager, suppress
import io
import json
import os
import struct
import subprocess
import sys
import threading
import wave

MAGIC = 0x43564253          # the bytes S B V C
VERSION = 1
HELLO, REQUEST, REPLY, VOCABULARY, CANCEL, LOG, BYE = 1, 3, 4, 5, 6, 7, 8
STATUS_OK, STATUS_CANCELLED, STATUS_FAILED = 1, 5, 6
PROBE_VOCABULARY = ('закрой дверь', 'что вокруг', 'проверка связи')

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


# --- the wire ---------------------------------------------------------------

def frame(kind, body=b''):
    return struct.pack('<IHHII', MAGIC, VERSION, kind, len(body), 0) + body


def put_string(text):
    raw = text.encode('utf-8')
    return struct.pack('<I', len(raw)) + raw


def take_string(body, at):
    (count,) = struct.unpack_from('<I', body, at)
    at += 4
    if count >= 4096 or count > len(body) - at:
        raise AssertionError('invalid string length %d' % count)
    return body[at:at + count].decode('utf-8'), at + count


def read_exactly(pipe, count):
    out = b''
    while len(out) < count:
        piece = pipe.read(count - len(out))
        if not piece:
            return None
        out += piece
    return out


def read_frame(pipe):
    head = read_exactly(pipe, 16)
    if head is None:
        return None
    magic, version, kind, length, reserved = struct.unpack('<IHHII', head)
    if magic != MAGIC:
        raise AssertionError('magic is %08x and not %08x' % (magic, MAGIC))
    if version != VERSION:
        raise AssertionError('version is %d and not %d' % (version, VERSION))
    if reserved != 0:
        raise AssertionError('reserved is %d and not 0' % reserved)
    if length > 67108864:
        raise AssertionError('bodyBytes %d is above the ceiling' % length)
    body = read_exactly(pipe, length) if length else b''
    if body is None:
        raise AssertionError('the body of a frame of type %d never arrived' % kind)
    return kind, body


def parse_hello(body):
    protocol, max_samples = struct.unpack_from('<II', body, 0)
    backend, at = take_string(body, 8)
    model_id, _ = take_string(body, at)
    return {'protocol': protocol, 'maxSamples': max_samples,
            'backend': backend, 'modelId': model_id}


def parse_log(body):
    (level,) = struct.unpack_from('<i', body, 0)
    key, at = take_string(body, 4)
    (count,) = struct.unpack_from('<i', body, at)
    if not 0 <= count <= 16:
        raise AssertionError('invalid log argument count %d' % count)
    at += 4
    args = []
    for _ in range(count):
        one, at = take_string(body, at)
        args.append(one)
    return {'level': level, 'key': key, 'args': args}


def parse_reply(body):
    utterance, = struct.unpack_from('<q', body, 0)
    serial, status, latency, lost, fragments = struct.unpack_from('<iiiIi', body, 8)
    if not 0 <= fragments <= 4096:
        raise AssertionError('invalid fragment count %d' % fragments)
    at = 28
    pieces = []
    for _ in range(fragments):
        start, end, score, ends, last_word, no_speech, gap, words = (
            struct.unpack_from('<iififfii', body, at))
        at += 32
        text, at = take_string(body, at)
        pieces.append({'startMs': start, 'endMs': end, 'score': score,
                       'endsSentence': ends, 'lastWordProb': last_word,
                       'noSpeechProb': no_speech, 'medianGapMs': gap,
                       'words': words, 'text': text})
    failed, at = take_string(body, at)
    return {'utteranceId': utterance, 'serial': serial, 'status': status,
            'latencyMs': latency, 'lostSamples': lost, 'fragments': pieces,
            'failed': failed}


def request_body(utterance_id, turn_id, serial, final, samples, *, lost_samples=0, deadline_ms=0):
    head = struct.pack('<qqiiIII', utterance_id, turn_id, serial, 1 if final else 0,
                       lost_samples, deadline_ms, len(samples))
    return head + samples.tobytes()


# --- the child --------------------------------------------------------------

def settings():
    path = os.path.join(ROOT, 'config', 'build.json')
    with io.open(path, encoding='utf-8') as handle:
        return json.load(handle)['deploy']


def profile_for(weights, default='whisper-ru'):
    """Mirror standard weight directory names while keeping custom profiles explicit."""
    folder = os.path.basename(os.path.normpath(weights)).lower()
    return folder if folder in ('whisper-ru-small', 'whisper-ru-turbo') else default


def paths(args):
    deploy = settings()
    store = deploy.get('weightsStore', os.path.join(ROOT, 'weights'))
    selected = args.set or 'whisper-ru-small'
    if args.weights and not args.set:
        # The child selects recognition settings by model ID. Keep unlabelled
        # third-party weights on the generic path unless --set is explicit.
        selected = profile_for(args.weights)
    return {
        'exe': args.child or os.path.join(ROOT, 'child', 'build', 'Release',
                                          'SpeechBrokerWhisperChild.exe'),
        'library': args.library or os.path.join(ROOT, 'child', 'runtime', 'whisper.dll'),
        'weights': args.weights or os.path.join(store, selected),
        'model_id': selected,
        'takes': args.takes or os.path.normpath(
            os.path.join(ROOT, '..', 'tools', 'audiolab', 'takes')),
    }


def start_child(place, parent_pid=None, model_id=None, *, threads=0):
    line = [place['exe'],
            '--model-id', model_id or place.get('model_id', 'whisper-ru'),
            '--weights', place['weights'],
            '--library', place['library'],
            '--device', 'cpu',
            '--beam-size', '5',
            '--threads', str(threads),
            '--language', 'ru',
            '--max-samples', '320000']
    if parent_pid is not None:
        line += ['--parent-pid', str(parent_pid)]
    return subprocess.Popen(line, stdin=subprocess.PIPE, stdout=subprocess.PIPE)


@contextmanager
def owned(child):
    """Reap every test process even on protocol errors or interrupted tests."""
    try:
        yield child
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=10)
        for pipe in (child.stdin, child.stdout):
            if pipe is not None:
                with suppress(BrokenPipeError):
                    pipe.close()


def exchange(child, expected, logs, outgoing=b'', seconds=120):
    """Bound both directions, including a partial frame or a child that never reads."""
    expired = threading.Event()

    def abort():
        if child.poll() is None:
            expired.set()
            child.kill()

    # A time check around read_frame cannot interrupt a blocking pipe read.
    # Closing this test child's end releases a blocked read or write on Windows.
    timer = threading.Timer(seconds, abort)
    timer.start()
    try:
        if outgoing:
            child.stdin.write(outgoing)
            child.stdin.flush()
        if expected is None:
            return
        while True:
            got = read_frame(child.stdout)
            if got is None:
                raise AssertionError('the pipe closed before frame %d' % expected)
            kind, body = got
            if kind == LOG:
                logs.append(parse_log(body))
                continue
            if kind != expected:
                raise AssertionError('frame %d arrived while waiting for %d' % (kind, expected))
            return body
    finally:
        timer.cancel()
        timer.join()
        if expired.is_set():
            child.wait(timeout=10)
            raise AssertionError('pipe exchange timed out after %g seconds' % seconds) from None


def read_wav(path):
    with wave.open(path, 'rb') as handle:
        if handle.getnchannels() != 1:
            raise AssertionError('%s is not mono' % path)
        if handle.getframerate() != 16000:
            raise AssertionError('%s is %d Hz and not 16000' % (path, handle.getframerate()))
        if handle.getsampwidth() != 2:
            raise AssertionError('%s is not 16-bit' % path)
        raw = handle.readframes(handle.getnframes())
    pcm = array.array('h')
    pcm.frombytes(raw)
    return array.array('f', [sample / 32768.0 for sample in pcm])


def silence(seconds=1.0):
    return array.array('f', [0.0] * int(16000 * seconds))


def ended(child, seconds):
    """Wait for the child to leave. Returns its exit code, or None if it stayed."""
    try:
        return child.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        return None


# --- the cases --------------------------------------------------------------

class Run:
    def __init__(self):
        self.failures = []
        self.notes = []

    def case(self, name, body):
        try:
            note = body()
            print('  ok   %-22s %s' % (name, note or ''))
        except Exception as problem:            # noqa: BLE001 - a case may fail any way it likes
            self.failures.append(name)
            print('  FAIL %-22s %s' % (name, problem))


def main():
    # Recognised speech is the one thing that stays in its own language, so the
    # console has to be able to print it. A Windows console is cp1251 here and
    # would otherwise turn the whole answer into question marks.
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser()
    parser.add_argument('--take', default='fireball-ru')
    parser.add_argument('--set', help='Model ID and default weights directory name '
                                      '(default whisper-ru-small, or inferred from --weights)')
    parser.add_argument('--child')
    parser.add_argument('--library')
    parser.add_argument('--weights')
    parser.add_argument('--takes')
    args = parser.parse_args()
    place = paths(args)

    for what in ('exe', 'library', 'weights'):
        if not os.path.exists(place[what]):
            print('there is no %s: %s' % (what, place[what]))
            return 2
    take = os.path.join(place['takes'], args.take + '.wav')
    if not os.path.exists(take):
        print('there is no take: %s' % take)
        return 2

    print('child   %s' % place['exe'])
    print('model   %s' % place['model_id'])
    print('weights %s' % place['weights'])
    print('take    %s' % take)
    print()

    run = Run()
    samples = read_wav(take)
    logs = []

    with owned(start_child(place)) as child:
        conversation(run, child, logs, samples, place['model_id'])
    check_endings(run, place, logs)
    return summarize(run, logs)


def checked_hello(child, logs, expected_model):
    said = parse_hello(exchange(child, HELLO, logs))
    if said['protocol'] != VERSION:
        raise AssertionError('Hello says protocol %d' % said['protocol'])
    if said['modelId'] != expected_model:
        raise AssertionError('Hello echoes model id %r, expected %r' %
                             (said['modelId'], expected_model))
    if said['maxSamples'] <= 0:
        raise AssertionError('Hello says maxSamples %d' % said['maxSamples'])
    return said


def conversation(run, child, logs, samples, expected_model):
    def hello():
        said = checked_hello(child, logs, expected_model)
        return '%s, model %s, up to %d samples' % (
            said['backend'], said['modelId'], said['maxSamples'])

    run.case('hello', hello)

    def vocabulary():
        words = PROBE_VOCABULARY
        body = struct.pack('<i', len(words)) + b''.join(put_string(w) for w in words)
        exchange(child, None, logs, frame(VOCABULARY, body))
        return '%d phrases sent, no answer is owed' % len(words)

    run.case('vocabulary', vocabulary)

    def speech():
        request = frame(REQUEST, request_body(11, 1, 1, True, samples))
        reply = parse_reply(exchange(child, REPLY, logs, request))
        if reply['utteranceId'] != 11:
            raise AssertionError('reply carries utteranceId %d' % reply['utteranceId'])
        if reply['serial'] != 1:
            raise AssertionError('reply carries serial %d' % reply['serial'])
        if reply['status'] != STATUS_OK:
            raise AssertionError('status %d, failed %r' % (reply['status'], reply['failed']))
        if not reply['fragments']:
            raise AssertionError('no fragments for a take that has speech in it')
        speech.reply = reply
        said = ' | '.join(piece['text'].strip() for piece in reply['fragments'])
        return '%d ms, %d piece(s): %s' % (reply['latencyMs'], len(reply['fragments']), said)

    run.case('request and reply', speech)

    def shape():
        reply = getattr(speech, 'reply', None)
        if reply is None:
            raise AssertionError('there was no reply to look at')
        last_end = -1
        for piece in reply['fragments']:
            if piece['startMs'] > piece['endMs']:
                raise AssertionError('a piece ends before it starts')
            if piece['startMs'] < last_end:
                raise AssertionError('pieces overlap or are out of order')
            last_end = piece['endMs']
            if not (0.0 <= piece['score'] <= 1.0):
                raise AssertionError('score %r is not a probability' % piece['score'])
            for field, floor in (('endsSentence', -1), ('medianGapMs', -1), ('words', -1)):
                if piece[field] < floor:
                    raise AssertionError('%s is %r' % (field, piece[field]))
            for field in ('lastWordProb', 'noSpeechProb'):
                value = piece[field]
                if value != -1.0 and not (0.0 <= value <= 1.0):
                    raise AssertionError('%s is %r - neither a probability nor the sentinel'
                                         % (field, value))
        return 'ordered, no overlap, sentinels lawful'

    run.case('fragment shape', shape)

    def quiet():
        request = frame(REQUEST, request_body(12, 2, 1, True, silence(1.0)))
        reply = parse_reply(exchange(child, REPLY, logs, request))
        if reply['utteranceId'] != 12:
            raise AssertionError('reply carries utteranceId %d' % reply['utteranceId'])
        if reply['status'] != STATUS_OK:
            raise AssertionError('status %d for a lawful quiet buffer' % reply['status'])
        # A quiet buffer answered with text is NOT a failure here: it is exactly
        # what the adapter's silence probe exists to record, and the honest thing
        # is to report it rather than to fail the wire for it.
        if reply['fragments']:
            said = ' | '.join(p['text'].strip() for p in reply['fragments'])
            run.notes.append('silence was answered with text: %s' % said)
            return 'answered with %d piece(s) - the model invents' % len(reply['fragments'])
        return 'answered with no fragments, which is the honest answer'

    run.case('one second of silence', quiet)

    def cancel():
        request = frame(REQUEST, request_body(13, 3, 1, True, samples))
        request += frame(CANCEL, struct.pack('<q', 13))
        reply = parse_reply(exchange(child, REPLY, logs, request))
        if reply['utteranceId'] != 13:
            raise AssertionError('reply carries utteranceId %d' % reply['utteranceId'])
        if reply['status'] not in (STATUS_OK, STATUS_CANCELLED):
            raise AssertionError('status %d after a cancel' % reply['status'])
        return 'answered anyway with status %d - the debt is paid either way' % reply['status']

    run.case('cancel is advisory', cancel)

    def farewell():
        exchange(child, None, logs, frame(BYE))
        code = ended(child, 20)
        if code is None:
            child.kill()
            raise AssertionError('the child stayed after Bye')
        if code != 0:
            raise AssertionError('exit code %d after Bye' % code)
        return 'left with 0'

    run.case('bye', farewell)


def check_endings(run, place, logs):
    # Each ending needs a child of its own: the conversation is over afterwards.
    def closed_stdin():
        with owned(start_child(place)) as one:
            checked_hello(one, logs, place['model_id'])
            one.stdin.close()
            code = ended(one, 20)
            if code is None:
                raise AssertionError('the child stayed after its stdin closed')
            if code != 0:
                raise AssertionError('exit code %d after a closed stdin' % code)
            return 'left with 0'

    run.case('closed stdin', closed_stdin)

    def invalid_header(magic, reserved):
        with owned(start_child(place)) as one:
            checked_hello(one, logs, place['model_id'])
            exchange(one, None, logs, struct.pack('<IHHII', magic, VERSION, REQUEST, 0, reserved))
            code = ended(one, 20)
            if code is None:
                raise AssertionError('the child stayed after an unidentifiable frame')
            if code != 2:
                raise AssertionError('exit code %d, and the protocol says 2' % code)
            return 'left with 2, as the protocol says'

    run.case('unidentifiable frame', lambda: invalid_header(0xDEADBEEF, 0))
    run.case('nonzero reserved', lambda: invalid_header(MAGIC, 1))

    def orphan():
        # A parent that exists and can be ended. The child opens it and waits on
        # it: this is the belt to the Job Object's braces, and it is the half that
        # can be checked without the game.
        line = [sys.executable, '-IB', '-c', 'import sys; sys.stdin.buffer.read()']
        with owned(subprocess.Popen(line, stdin=subprocess.PIPE)) as parent, \
                owned(start_child(place, parent_pid=parent.pid)) as one:
            checked_hello(one, logs, place['model_id'])
            parent.kill()
            parent.wait(timeout=20)
            code = ended(one, 30)
            if code is None:
                raise AssertionError('the child outlived the parent it was told to watch')
            return 'left with %d when the parent went away' % code

    run.case('the parent goes away', orphan)


def summarize(run, logs):
    print()
    if logs:
        print('log frames the child sent (keys, never rendered text):')
        for one in logs[:12]:
            print('  level %d  %s  %s' % (one['level'], one['key'], ' | '.join(one['args'])))
        if len(logs) > 12:
            print('  ... and %d more' % (len(logs) - 12))
        print()
    for note in run.notes:
        print('note: %s' % note)
    if run.failures:
        print()
        print('FAILED: %s' % ', '.join(run.failures))
        return 1
    print('every case passed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
