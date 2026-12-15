from io import BytesIO
from unittest import TestCase
from zipfile import ZipFile

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject, DictionaryObject

from voiceu.books import extract, passages


def sample_epub(extra=""):
    stream = BytesIO()
    with ZipFile(stream, 'w') as archive:
        archive.writestr('META-INF/container.xml', '<container><rootfile full-path="O/book.opf"/></container>')
        archive.writestr('O/book.opf', """<package xmlns="http://www.idpf.org/2007/opf">
            <manifest><item id="b" href="two%202.xhtml"/><item id="a" href="one.xhtml"/></manifest>
            <spine><itemref idref="a"/><itemref idref="b"/></spine></package>""")
        archive.writestr('O/one.xhtml', '<body><h1>One</h1><p>The sun rose above the hills and the day began.</p>' + extra + '</body>')
        archive.writestr('O/two 2.xhtml', '<body><script>skip</script><h2>Two</h2><p>We gathered our belongings and set out on the long journey home.</p></body>')
    return stream.getvalue()


class BookTests(TestCase):
    def test_spine(self):
        parts = extract(sample_epub())
        self.assertEqual([part['title'] for part in parts], ['1 · One', '2 · Two'])
        self.assertNotIn('skip', parts[1]['text'])

    def test_multiple_chapters_in_one_spine_item(self):
        parts = extract(sample_epub('<h1>Interlude</h1><p>Later.</p>'))
        self.assertEqual(parts[1]['title'], '2 · Interlude')
        self.assertNotIn('Interlude', parts[0]['text'])
        self.assertIn('Later.', parts[1]['text'])

    def test_pdf_keeps_page_numbers(self):
        writer = PdfWriter()
        writer.add_blank_page(300, 300)
        page = writer.add_blank_page(300, 300)
        contents = DecodedStreamObject()
        font = DictionaryObject({NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
        contents.set_data(b'BT /F1 12 Tf (Page two) Tj ET')
        page[NameObject('/Contents')] = writer._add_object(contents)
        file = BytesIO()
        writer.write(file)
        self.assertEqual(extract(file.getvalue()), [
            {'title': 'Page 1', 'text': ''}, {'title': 'Page 2', 'text': 'Page two'}])

    def test_passages(self):
        text = 'The rain fell. ' * 70
        chunks = list(passages(['', text]))
        self.assertEqual(' '.join(t for _, t in chunks), text.strip())
        self.assertTrue(all(i == 1 and len(t) <= 300 for i, t in chunks))

    def test_invalid(self):
        with self.assertRaises(ValueError):
            extract(b'not a book')

    def test_natural_breaks(self):
        sentence = 'Dr. Lee saw the rain falling softly on the old porch.'
        parts = list(passages([(sentence + ' ') * 6]))
        self.assertEqual([part for _, part in parts], [' '.join([sentence] * 3)] * 2)
        clause = ' '.join(['word'] * 19) + ','
        self.assertEqual(list(passages([clause + ' more' * 21]))[0][1], clause)
        self.assertEqual(list(passages(['One line\nwraps here.\n\nAnother paragraph.'])),
                         [(0, 'One line wraps here.'), (0, 'Another paragraph.')])
