/** Strict JSONL framing: only LF is a record boundary. */
export class JsonlDecoder {
  constructor(onRecord) {
    this.onRecord = onRecord;
    this.buffer = '';
  }

  push(chunk) {
    this.buffer += chunk;
    let index;
    while ((index = this.buffer.indexOf('\n')) >= 0) {
      let line = this.buffer.slice(0, index);
      this.buffer = this.buffer.slice(index + 1);
      if (line.endsWith('\r')) line = line.slice(0, -1);
      if (!line.trim()) continue;
      this.onRecord(line);
    }
  }

  end() {
    if (!this.buffer.trim()) return;
    const line = this.buffer.endsWith('\r') ? this.buffer.slice(0, -1) : this.buffer;
    this.buffer = '';
    this.onRecord(line);
  }
}

export class JsonlWriter {
  constructor(stream = process.stdout) {
    this.stream = stream;
    this.chain = Promise.resolve();
    this.closed = false;
  }

  write(record) {
    if (this.closed) return Promise.resolve();
    const payload = Buffer.from(JSON.stringify(record) + '\n', 'utf8');
    this.chain = this.chain.then(() => new Promise((resolve, reject) => {
      this.stream.write(payload, (error) => {
        if (error) reject(error);
        else resolve();
      });
    })).catch((error) => {
      this.closed = true;
      throw error;
    });
    return this.chain;
  }

  close() {
    this.closed = true;
  }
}

