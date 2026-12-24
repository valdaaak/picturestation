// SPDX-License-Identifier: GPL-3.0-or-later
package org.picturestation.app.ui

import android.content.Intent
import android.net.Uri
import android.text.format.Formatter
import android.widget.Toast
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.TextButton
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import org.json.JSONObject
import org.picturestation.app.AppViewModel
import org.picturestation.app.R
import org.picturestation.app.data.Api
import org.picturestation.app.data.Item
import org.picturestation.app.data.formatTaken
import java.util.Locale

private val SheetBg = Color(0xFF16181C)

/** What the gallery knows about one photo or video: file, date, camera, album, location, people, tags and comments
 *  (the web viewer's Info panel). Opened by a swipe up in the viewer or its Info button. */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun InfoSheet(vm: AppViewModel, item: Item, onClose: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = false)
    var data by remember(item.id) { mutableStateOf<JSONObject?>(null) }
    var failed by remember(item.id) { mutableStateOf(false) }
    var comments by remember(item.id) { mutableStateOf<List<JSONObject>?>(null) }
    var draft by remember(item.id) { mutableStateOf("") }
    var sending by remember { mutableStateOf(false) }
    var writing by remember { mutableStateOf(false) }
    val fieldFocus = remember { FocusRequester() }
    val slovak = Locale.getDefault().language in listOf("sk", "cs")
    val noDate = stringResource(R.string.no_date)
    val commentFailed = stringResource(R.string.comment_failed)
    val commentMany = stringResource(R.string.comment_too_many)

    suspend fun loadComments() {
        comments = try {
            val arr = vm.api.call("comment.php", "SYNO.PhotoStation.Comment", "list", mapOf("id" to item.id)).optJSONArray("comments")
            (0 until (arr?.length() ?: 0)).mapNotNull { arr?.optJSONObject(it) }
        } catch (e: Api.ApiException) { emptyList() }
    }
    LaunchedEffect(item.id) {
        try {
            val d = vm.api.call("photo.php", "SYNO.PhotoStation.Photo", "getinfo",
                mapOf("id" to item.id, "additional" to "photo_exif,video_codec,tags"))
            data = d.optJSONArray("items")?.optJSONObject(0)
            if (data == null) failed = true
        } catch (e: Api.ApiException) { failed = true }
        loadComments()
    }

    ModalBottomSheet(onDismissRequest = onClose, sheetState = sheet, containerColor = SheetBg, contentColor = Paper) {
        Column(modifier = Modifier.fillMaxWidth().verticalScroll(rememberScrollState())
            .padding(horizontal = 20.dp).padding(bottom = 24.dp).navigationBarsPadding()) {
            val d = data
            if (d == null) {
                if (failed) Text(stringResource(R.string.load_failed), color = Muted)
                else CircularProgressIndicator(color = Paper, modifier = Modifier.align(Alignment.CenterHorizontally).padding(24.dp))
                return@Column
            }
            val info = d.optJSONObject("info") ?: JSONObject()
            val add = d.optJSONObject("additional") ?: JSONObject()
            val ex = add.optJSONObject("photo_exif") ?: JSONObject()
            val vc = add.optJSONObject("video_codec") ?: JSONObject()
            val video = d.optString("type") == "video"
            fun s(o: JSONObject, k: String) = o.optString(k, "").takeIf { it.isNotBlank() && it != "0" && it != "null" }

            Text(info.optString("name", item.name), fontSize = 18.sp, fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(bottom = 12.dp))
            Row2(stringResource(R.string.info_date), info.optString("takendate").takeIf { it.isNotEmpty() }?.let { formatTaken(it, slovak, noDate) })
            val rx = info.optInt("resolutionx"); val ry = info.optInt("resolutiony")
            Row2(stringResource(R.string.info_dimensions), if (rx > 0 && ry > 0) "$rx × $ry" else null)
            Row2(stringResource(R.string.info_size), info.optLong("size").takeIf { it > 0 }?.let { Formatter.formatShortFileSize(ctx, it) })
            if (video) {
                val ms = info.optString("duration").toLongOrNull() ?: 0L
                Row2(stringResource(R.string.info_duration), if (ms > 0) "%d:%02d".format(ms / 60000, ms / 1000 % 60) else null)
                Row2(stringResource(R.string.info_codec), listOfNotNull(s(vc, "vcodec"), s(vc, "acodec")).joinToString(" / ").ifEmpty { null })
            }
            Row2(stringResource(R.string.info_camera), listOfNotNull(s(ex, "camera"), s(ex, "camera_model")).joinToString(" ").ifEmpty { null })
            Row2(stringResource(R.string.info_lens), s(ex, "lens"))
            Row2(stringResource(R.string.info_exposure), s(ex, "exposure"))
            Row2(stringResource(R.string.info_aperture), s(ex, "aperture"))
            Row2("ISO", s(ex, "iso"))
            Row2(stringResource(R.string.info_focal), s(ex, "focal_length"))
            Row2(stringResource(R.string.info_album), add.optString("file_location", item.path).trim('/').substringBeforeLast('/', "").ifEmpty { null })
            Row2(stringResource(R.string.info_place), s(info, "place"))
            val gps = ex.optJSONObject("gps") ?: info.optJSONObject("gps")
            val lat = gps?.optDouble("lat", 0.0) ?: 0.0; val lng = gps?.optDouble("lng", 0.0) ?: 0.0
            if (lat != 0.0 || lng != 0.0) {
                // a map app of the phone shows the spot
                Row2(stringResource(R.string.info_location), String.format(Locale.US, "%.5f, %.5f", lat, lng), link = true) {
                    val uri = Uri.parse(String.format(Locale.US, "geo:%.6f,%.6f?q=%.6f,%.6f", lat, lng, lat, lng))
                    try { ctx.startActivity(Intent(Intent.ACTION_VIEW, uri)) }
                    catch (e: Exception) {
                        ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(String.format(Locale.US,
                            "https://www.openstreetmap.org/?mlat=%.6f&mlon=%.6f#map=16/%.6f/%.6f", lat, lng, lat, lng))))
                    }
                }
            }

            val people = info.optJSONArray("people")?.let { a -> (0 until a.length()).mapNotNull { a.optJSONObject(it)?.optString("name")?.takeIf(String::isNotEmpty) } }.orEmpty()
            val tags = info.optJSONArray("tags")?.let { a -> (0 until a.length()).mapNotNull { a.optJSONObject(it)?.optString("name")?.takeIf(String::isNotEmpty) } }.orEmpty()
            if (people.isNotEmpty()) Chips(stringResource(R.string.info_in_photo), people, Color(0xFFFFD37A))
            if (tags.isNotEmpty()) Chips(stringResource(R.string.tags), tags, Paper)

            HorizontalDivider(color = Color(0xFF2A2E35), modifier = Modifier.padding(vertical = 16.dp))
            val list = comments
            Text(if (list.isNullOrEmpty()) stringResource(R.string.comments) else stringResource(R.string.comments_n, list.size),
                fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(bottom = 8.dp))
            if (list == null) CircularProgressIndicator(color = Paper, modifier = Modifier.padding(8.dp))
            else if (list.isEmpty() && !vm.allowComment) Text(stringResource(R.string.comments_none), color = Muted)
            list?.forEach { c ->
                Column(modifier = Modifier.padding(bottom = 10.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(c.optString("name"), fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                        Text("  " + c.optString("date").take(16), color = Muted, fontSize = 12.sp)
                    }
                    Text(c.optString("comment"), fontSize = 14.sp)
                }
            }
            // the comment is written in a dialog: a dialog stays above the keyboard, the sheet does not
            if (vm.allowComment) OutlinedButton(onClick = { writing = true }, modifier = Modifier.padding(top = 4.dp)) {
                Text(stringResource(R.string.comment_hint), color = Paper)
            }
            if (writing) AlertDialog(
                onDismissRequest = { if (!sending) writing = false },
                text = {
                    OutlinedTextField(
                        value = draft, onValueChange = { if (it.length <= 2000) draft = it },
                        placeholder = { Text(stringResource(R.string.comment_hint)) }, minLines = 3,
                        modifier = Modifier.fillMaxWidth().focusRequester(fieldFocus),
                    )
                    LaunchedEffect(Unit) { fieldFocus.requestFocus() }
                },
                confirmButton = {
                    TextButton(enabled = draft.isNotBlank() && !sending, onClick = {
                        val text = draft.trim()
                        sending = true
                        scope.launch {
                            try {
                                vm.api.call("comment.php", "SYNO.PhotoStation.Comment", "create",
                                    mapOf("id" to item.id, "name" to "", "email" to "", "comment" to text))
                                draft = ""; writing = false; loadComments()
                            } catch (e: Api.ApiException) {
                                Toast.makeText(ctx, if (e.code == 493) commentMany else commentFailed, Toast.LENGTH_SHORT).show()
                            } finally { sending = false }
                        }
                    }) { Text(stringResource(R.string.comment_add)) }
                },
                dismissButton = { TextButton(onClick = { writing = false }) { Text(stringResource(R.string.cancel)) } },
            )
        }
    }
}

@Composable
private fun Row2(label: String, value: String?, link: Boolean = false, onClick: (() -> Unit)? = null) {
    if (value.isNullOrBlank()) return
    Row(modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp)
        .let { if (onClick != null) it.clickable(onClick = onClick) else it }) {
        Text(label, color = Muted, fontSize = 14.sp, modifier = Modifier.width(110.dp))
        Text(value, color = if (link) Amber else Paper, fontSize = 14.sp)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Chips(title: String, names: List<String>, color: Color) {
    Text(title, fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(top = 16.dp, bottom = 8.dp))
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        names.forEach { n ->
            Surface(shape = RoundedCornerShape(50), color = Color(0xFF23272E), contentColor = color) {
                Text(n, fontSize = 13.sp, modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp))
            }
        }
    }
}
