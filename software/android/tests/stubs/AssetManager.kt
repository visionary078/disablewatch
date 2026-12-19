package android.content.res
class AssetManager {
    fun open(name: String): java.io.InputStream = java.io.File("software/android/app/src/main/assets", name).inputStream()
}
