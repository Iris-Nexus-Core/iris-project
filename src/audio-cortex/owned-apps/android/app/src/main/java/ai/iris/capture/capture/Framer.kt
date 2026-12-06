package ai.iris.capture.capture

/** Cuts 16 kHz mono int16 blocks into exact 320-sample frames, stamping each with the epoch time of its first
 * sample (anchored on the first block, advanced by sample count; re-anchored after a >200 ms stall). */
class Framer {
    private val buf = ShortArray(FrameFormat.SAMPLES_PER_FRAME)
    private var fill = 0
    private var anchor = Double.NaN
    private var emitted = 0L

    fun reset() { fill = 0; anchor = Double.NaN; emitted = 0 }

    fun push(block: ShortArray, n: Int, blockT: Double, out: (Double, ShortArray) -> Unit) {
        val spf = FrameFormat.SAMPLES_PER_FRAME
        val sr = FrameFormat.SAMPLE_RATE.toDouble()
        if (anchor.isNaN()) anchor = blockT - fill / sr
        else {
            val expected = anchor + (emitted * spf + fill) / sr
            if (Math.abs(blockT - expected) > 0.2) anchor = blockT - (emitted * spf + fill) / sr
        }
        var i = 0
        while (i < n) {
            val take = minOf(spf - fill, n - i)
            System.arraycopy(block, i, buf, fill, take)
            fill += take; i += take
            if (fill == spf) {
                out(anchor + emitted * spf / sr, buf.copyOf())
                emitted++; fill = 0
            }
        }
    }
}
