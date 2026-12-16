"""SEO endpoints: dynamic robots.txt and XML sitemap for Verve Store."""

from xml.sax.saxutils import escape

from django.db import OperationalError, ProgrammingError
from django.http import HttpResponse
from django.urls import reverse

from products_app.models import Category, Product


def _absolute_url(request, path):
    scheme = 'https' if request.is_secure() else request.scheme
    return f'{scheme}://{request.get_host()}{path}'


def robots_txt_view(request):
    """Serve robots.txt disallowing private/transactional routes and pointing to sitemap.xml."""
    sitemap_url = _absolute_url(request, reverse('sitemap-xml'))
    lines = [
        'User-agent: *',
        'Allow: /',
        'Allow: /shop/',
        'Allow: /products/',
        'Disallow: /admin/',
        'Disallow: /auth/',
        'Disallow: /cart/',
        'Disallow: /checkout/',
        'Disallow: /orders/',
        'Disallow: /wishlist/',
        'Disallow: /api/',
        'Disallow: /ai/',
        'Disallow: /delivery-eta/',
        'Disallow: /shop/search-image/',
        f'Sitemap: {sitemap_url}',
        '',
    ]
    return HttpResponse('\n'.join(lines), content_type='text/plain; charset=utf-8')


def sitemap_xml_view(request):
    """Serve dynamic XML sitemap covering home, catalog, categories, and available products."""
    entries = [
        (_absolute_url(request, reverse('home')), 'daily', '1.0'),
        (_absolute_url(request, reverse('shop')), 'daily', '0.9'),
    ]

    try:
        for category in Category.objects.order_by('id'):
            url = _absolute_url(request, f"{reverse('shop')}?category={category.slug}")
            entries.append((url, 'weekly', '0.8'))

        for product in Product.objects.filter(available=True).order_by('id'):
            url = _absolute_url(request, reverse('product-detail-page', args=[product.pk]))
            entries.append((url, 'weekly', '0.8'))
    except (OperationalError, ProgrammingError):
        pass

    xml_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for loc, changefreq, priority in entries:
        xml_lines.append('  <url>')
        xml_lines.append(f'    <loc>{escape(loc)}</loc>')
        xml_lines.append(f'    <changefreq>{changefreq}</changefreq>')
        xml_lines.append(f'    <priority>{priority}</priority>')
        xml_lines.append('  </url>')
    xml_lines.append('</urlset>')
    xml_lines.append('')

    return HttpResponse('\n'.join(xml_lines), content_type='application/xml; charset=utf-8')
