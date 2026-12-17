package com.toy.networkplayer.data

enum class MediaKind { FOLDER, VIDEO, IMAGE, OTHER }

/** 공유폴더 안의 파일이나 폴더 하나. path는 공유 루트 기준, 구분자는 '\'. */
data class SmbEntry(
    val name: String,
    val path: String,
    val isDirectory: Boolean,
    val size: Long,
    /** 마지막으로 바뀐 시각(ms). 모르면 0. */
    val modified: Long = 0L,
    /**
     * 이 위치에 파일이 생긴 시각(ms). 모르면 0.
     * 윈도우는 파일을 복사해 넣으면 '수정한 날짜'는 원본 그대로 두고 '만든 날짜'를 복사한 시각으로 정한다.
     * 그래서 "폴더에 넣은 순서"로 줄 세울 때 이 값을 쓴다.
     */
    val created: Long = 0L,
) {
    val kind: MediaKind
        get() = when {
            isDirectory -> MediaKind.FOLDER
            extension in VIDEO_EXT -> MediaKind.VIDEO
            extension in IMAGE_EXT -> MediaKind.IMAGE
            else -> MediaKind.OTHER
        }

    val isSubtitle: Boolean get() = !isDirectory && extension in SUBTITLE_EXT

    /** 확장자를 뺀 이름. 같은 이름의 자막을 찾을 때 쓴다. */
    val baseName: String get() = name.substringBeforeLast('.')

    private val extension: String get() = name.substringAfterLast('.', "").lowercase()

    companion object {
        val VIDEO_EXT = setOf(
            "mp4", "mkv", "avi", "mov", "wmv", "flv", "webm", "m4v", "ts", "m2ts", "mts",
            "mpg", "mpeg", "3gp", "rmvb", "asf", "vob", "ogv",
        )
        val IMAGE_EXT = setOf("jpg", "jpeg", "png", "gif", "bmp", "webp", "heic", "heif")
        val SUBTITLE_EXT = setOf("smi", "srt", "ass", "ssa", "sub", "vtt")
    }
}
