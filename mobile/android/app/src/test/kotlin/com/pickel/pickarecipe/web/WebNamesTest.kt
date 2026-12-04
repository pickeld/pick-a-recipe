package com.pickel.pickarecipe.web

import com.pickel.pickarecipe.web.WebNames.Field
import com.pickel.pickarecipe.web.WebNames.Fix
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class WebNamesTest {
    private val edit = "android.widget.EditText"

    private fun fix(
        className: String? = edit,
        editable: Boolean = false,
        text: String? = null,
        contentDescription: String? = null,
        hint: String? = null,
        tooltip: String? = null,
        supplemental: String? = "Title",
    ) = WebNames.fix(className, editable, text, contentDescription, hint, tooltip, supplemental)

    @Test
    fun aFilledTextFieldGetsItsLabelAsTooltip() {
        assertEquals(Fix(Field.Tooltip, "Title"), fix(text = "Maestro soup"))
    }

    @Test
    fun anEmptyTextFieldWithoutAHintGetsItsLabelAsHint() {
        // TalkBack 16 says only "Edit box" for an empty field and never reads its tooltip.
        assertEquals(Fix(Field.Hint, "Title"), fix(text = ""))
        assertEquals(Fix(Field.Hint, "Title"), fix(text = null))
        assertEquals(Fix(Field.Hint, "Title"), fix(text = "  ", hint = " "))
        assertEquals(Fix(Field.Hint, "Title"), fix(text = "", tooltip = "Shown to everyone"))
    }

    @Test
    fun anEmptyTextFieldWithAPlaceholderGetsATooltip() {
        assertEquals(Fix(Field.Tooltip, "Title"), fix(text = "", hint = "Maestro soup"))
    }

    @Test
    fun aFieldNamedByItsHintIsNotNamedAgainOnceFilled() {
        // Filled later, fresh node info carries no hint: the name moves to the tooltip, once.
        assertEquals(Fix(Field.Tooltip, "Title"), fix(text = "Maestro soup"))
        // Node info that kept the fixed hint is already named.
        assertNull(fix(text = "Maestro soup", hint = "Title"))
        assertNull(fix(text = "", hint = "Title"))
    }

    @Test
    fun aHebrewLabelIsKeptAsWritten() {
        assertEquals(Fix(Field.Tooltip, "כתובת המתכון"), fix(text = "https://x", supplemental = "כתובת המתכון"))
    }

    @Test
    fun noSupplementalNameChangesNothing() {
        assertNull(fix(supplemental = null))
        assertNull(fix(supplemental = ""))
        assertNull(fix(supplemental = "  \n\t "))
    }

    @Test
    fun theNameIsTrimmedAndItsSpacesCollapsed() {
        assertEquals(Fix(Field.Tooltip, "Recipe link"), fix(text = "https://x", supplemental = "  Recipe \n  link "))
    }

    @Test
    fun aNameAlreadyInTheTextIsNotRepeated() {
        assertNull(fix(text = "Title", supplemental = "Title"))
        assertNull(fix(text = "  TITLE ", supplemental = "title"))
    }

    @Test
    fun aTypedValueThatOnlyContainsTheNameStillGetsIt() {
        assertEquals(Fix(Field.Tooltip, "Search"), fix(text = "search soup", supplemental = "Search"))
        assertEquals(Fix(Field.Tooltip, "Title"), fix(text = "Title IX cake"))
        assertEquals(Fix(Field.Tooltip, "שם"), fix(text = "גשם", supplemental = "שם"))
    }

    @Test
    fun anEditableNodeOfAnotherClassIsATextField() {
        assertEquals(
            Fix(Field.Tooltip, "Unit"),
            fix(className = "android.widget.Spinner", editable = true, text = "grams", supplemental = "Unit"),
        )
    }

    @Test
    fun theDuplicateCheckIgnoresCaseAndWhitespace() {
        assertNull(fix(text = "  SEARCH   recipes ", supplemental = "search\nRecipes"))
    }

    @Test
    fun aNameAlreadyInTheHintIsNotRepeated() {
        assertNull(fix(hint = "Paste a recipe link", supplemental = "Recipe link"))
    }

    @Test
    fun aNameAlreadyInTheContentDescriptionOrTooltipIsNotRepeated() {
        assertNull(fix(contentDescription = "Title", supplemental = "Title"))
        assertNull(fix(tooltip = "Title (required)", supplemental = "title"))
        assertNull(fix(className = "android.widget.ProgressBar", contentDescription = "Import progress", supplemental = "Import progress"))
    }

    @Test
    fun aTextFieldThatAlreadyHasATooltipKeepsItAfterTheName() {
        assertEquals(Fix(Field.Tooltip, "Title, Shown to everyone"), fix(text = "soup", tooltip = "Shown to everyone"))
    }

    @Test
    fun aFixedNodeIsNotFixedAgain() {
        assertNull(fix(text = "soup", tooltip = "Title, Shown to everyone"))
        assertNull(fix(className = "android.widget.Button", text = "Metric", contentDescription = "Units, Metric", supplemental = "Units"))
    }

    @Test
    fun theDuplicateCheckMatchesWholeWordsOnly() {
        assertEquals(Fix(Field.Tooltip, "Name"), fix(hint = "Rename the event", supplemental = "Name"))
        assertEquals(Fix(Field.Hint, "Name"), fix(text = "", supplemental = "Name"))
        assertEquals(
            Fix(Field.ContentDescription, "Title, Subtitle"),
            fix(className = "android.widget.Button", text = "Subtitle", supplemental = "Title"),
        )
        assertNull(fix(className = "android.widget.Button", text = "Edit title", supplemental = "Title"))
    }

    @Test
    fun aTextFieldNeverGetsAContentDescription() {
        // TalkBack would read it instead of what the user typed.
        assertEquals(Field.Tooltip, fix(text = "soup", contentDescription = null)?.field)
    }

    @Test
    fun aPasswordFieldsMaskDoesNotHideItsLabel() {
        assertEquals(Fix(Field.Tooltip, "Password"), fix(text = "••••••", supplemental = "Password"))
        assertEquals(Fix(Field.Hint, "Password"), fix(text = "", supplemental = "Password"))
    }

    @Test
    fun aNodeThatIsNotATextFieldGetsAContentDescription() {
        assertEquals(
            Fix(Field.ContentDescription, "Import progress, Step 2 of 5"),
            fix(className = "android.widget.ProgressBar", text = "Step 2 of 5", supplemental = "Import progress"),
        )
        assertEquals(
            Fix(Field.ContentDescription, "Keep screen on"),
            fix(className = "android.widget.ToggleButton", supplemental = "Keep screen on"),
        )
        assertEquals(Fix(Field.ContentDescription, "Title"), fix(className = null))
    }

    @Test
    fun aPickerKeepsItsChoiceAfterItsName() {
        assertEquals(
            Fix(Field.ContentDescription, "Units, Metric"),
            fix(className = "android.widget.Button", text = "Metric", supplemental = "Units"),
        )
        assertEquals(
            Fix(Field.ContentDescription, "יחידות, מטרי"),
            fix(className = "android.widget.Button", text = "מטרי", supplemental = "יחידות"),
        )
    }

    @Test
    fun aNodeThatIsNotATextFieldKeepsItsOwnContentDescription() {
        assertNull(fix(className = "android.widget.Button", contentDescription = "Menu", supplemental = "Open menu options"))
    }

    @Test
    fun aBlankContentDescriptionCountsAsEmpty() {
        assertEquals(Fix(Field.ContentDescription, "Menu"), fix(className = "android.widget.Button", contentDescription = " ", supplemental = "Menu"))
    }

    @Test
    fun theClassNameMustMatchExactly() {
        assertEquals(Field.ContentDescription, fix(className = "android.widget.EditTextView")?.field)
    }
}
