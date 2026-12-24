package app.jarvis.assistant

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Matrix
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.hardware.camera2.params.OutputConfiguration
import android.hardware.camera2.params.SessionConfiguration
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.view.Surface
import android.view.TextureView
import java.io.ByteArrayOutputStream
import kotlin.math.roundToInt

/**
 * The back camera shown in [view], for one stay of [LookActivity] on the screen: made when the page appears, [shut] when it
 * goes. Pictures are taken from what is shown, so nothing is sent that isn't on the screen, and they exist in memory only.
 * [onLive] when the first picture is there, [onTrouble] with a line for the user when the camera can't be had. Both on the main thread.
 */
class PhoneCamera(private val context: Context, private val view: TextureView, private val onLive: () -> Unit, private val onTrouble: (String) -> Unit) : TextureView.SurfaceTextureListener {
    private val main = Handler(Looper.getMainLooper())
    private val thread = HandlerThread("jarvis-camera").apply { start() }
    private val work = Handler(thread.looper)

    @Volatile private var gone = false
    @Volatile var live = false
        private set
    @Volatile var hasLight = false
        private set
    @Volatile private var lightOn = false
    @Volatile private var zoom = 1f
    private var zoomMost = 1f
    /** Which way up the phone is held, in quarter turns clockwise; the page itself stays upright. */
    @Volatile var held = 0

    // Only on [thread].
    private var device: CameraDevice? = null
    private var session: CameraCaptureSession? = null
    private var request: CaptureRequest.Builder? = null
    private var focus = false

    init { view.surfaceTextureListener = this; if (view.isAvailable) view.surfaceTexture?.let { begin(it) } }

    override fun onSurfaceTextureAvailable(s: SurfaceTexture, w: Int, h: Int) = begin(s)
    override fun onSurfaceTextureSizeChanged(s: SurfaceTexture, w: Int, h: Int) = Unit
    override fun onSurfaceTextureDestroyed(s: SurfaceTexture): Boolean = true.also { shut() }
    override fun onSurfaceTextureUpdated(s: SurfaceTexture) { if (!live && !gone) { live = true; onLive() } }

    private fun trouble(why: String) { shut(); main.post { onTrouble(why) } }

    @SuppressLint("MissingPermission")                       // the page asks before it makes one of these
    private fun begin(texture: SurfaceTexture) { work.post {
        if (gone) return@post
        try {
            val cm = context.getSystemService(CameraManager::class.java)
            fun about(id: String) = cm.getCameraCharacteristics(id)
            val id = cm.cameraIdList.let { ids -> ids.firstOrNull { about(it).get(CameraCharacteristics.LENS_FACING) == CameraCharacteristics.LENS_FACING_BACK } ?: ids.firstOrNull() }
                ?: return@post trouble("This phone has no camera")
            val it = about(id)
            hasLight = it.get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
            if (Build.VERSION.SDK_INT >= 30) it.get(CameraCharacteristics.CONTROL_ZOOM_RATIO_RANGE)?.let { r -> zoomMost = r.upper.coerceAtMost(8f) }
            focus = it.get(CameraCharacteristics.CONTROL_AF_AVAILABLE_MODES)?.contains(CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE) == true
            val sizes = it.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)?.getOutputSizes(SurfaceTexture::class.java)?.map { s -> s.width to s.height }.orEmpty()
            LookRules.preview(sizes)?.let { (w, h) -> texture.setDefaultBufferSize(w, h) }
            val surface = Surface(texture)
            cm.openCamera(id, object : CameraDevice.StateCallback() {
                override fun onOpened(d: CameraDevice) { if (gone) { d.close(); return }; device = d; show(d, surface) }
                override fun onDisconnected(d: CameraDevice) { d.close(); if (!gone) trouble("Another app is using the camera") }
                override fun onError(d: CameraDevice, error: Int) { d.close(); if (!gone) trouble(if (error == ERROR_CAMERA_DISABLED) "The camera is switched off on this phone" else "The camera didn't start") }
            }, work)
        } catch (e: Exception) { trouble("The camera didn't start") }
    } }

    private fun show(d: CameraDevice, surface: Surface) = try {
        d.createCaptureSession(SessionConfiguration(SessionConfiguration.SESSION_REGULAR, listOf(OutputConfiguration(surface)), { work.post(it) }, object : CameraCaptureSession.StateCallback() {
            override fun onConfigured(s: CameraCaptureSession) {
                if (gone) return
                session = s
                request = d.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW).apply { addTarget(surface) }
                apply()
            }
            override fun onConfigureFailed(s: CameraCaptureSession) { if (!gone) trouble("The camera didn't start") }
        }))
    } catch (e: Exception) { trouble("The camera didn't start") }

    private fun apply() {
        val r = request ?: return
        if (focus) r.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE)
        r.set(CaptureRequest.FLASH_MODE, if (lightOn) CaptureRequest.FLASH_MODE_TORCH else CaptureRequest.FLASH_MODE_OFF)
        if (Build.VERSION.SDK_INT >= 30 && zoomMost > 1f) r.set(CaptureRequest.CONTROL_ZOOM_RATIO, zoom)
        try { session?.setRepeatingRequest(r.build(), null, work) } catch (e: Exception) { }
    }

    private fun change() { if (!gone) work.post { if (!gone) apply() } }

    fun light(on: Boolean): Boolean { if (!hasLight) return false; lightOn = on; change(); return true }
    val lit: Boolean get() = lightOn

    /** Two fingers: closer or further by [by]. */
    fun zoomBy(by: Float) { zoom = (zoom * by).coerceIn(1f, zoomMost); change() }

    /** [got] comes on another thread, or at once with null. */
    fun picture(side: Int, got: (ByteArray?) -> Unit) { main.post {
        val shown = if (live && !gone && view.width > 0) try {
            val k = side.toFloat() / maxOf(view.width, view.height)
            view.getBitmap((view.width * k).roundToInt(), (view.height * k).roundToInt())
        } catch (e: Exception) { null } else null
        if (shown == null) { got(null); return@post }
        val turn = held
        Solo.background {
            val jpg = try {
                // The page doesn't turn with the phone, so a phone held sideways sees everything lying down.
                val up = if (turn == 0) shown else Bitmap.createBitmap(shown, 0, 0, shown.width, shown.height, Matrix().apply { postRotate(turn.toFloat()) }, true).also { shown.recycle() }
                ByteArrayOutputStream().use { up.compress(Bitmap.CompressFormat.JPEG, 82, it); up.recycle(); it.toByteArray() }
            } catch (e: Throwable) { null }                 // out of memory included: the question still gets an answer
            got(jpg)
        }
    } }

    /** The camera is off once this has run; it isn't used again afterwards. */
    @Synchronized fun shut() {
        if (gone) return
        gone = true; live = false
        view.surfaceTextureListener = null
        work.post {
            try { session?.close() } catch (e: Exception) { }
            try { device?.close() } catch (e: Exception) { }
            session = null; device = null; request = null
            thread.quitSafely()
        }
    }
}
