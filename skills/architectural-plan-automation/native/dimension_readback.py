"""Treat incomplete native dimensions as missing evidence in every readback."""
def failures(rows, stage):
    return [dict(check='dimension-readback', object=str(row['handle']),
                 detail=f"{stage} {row.get('type')} {row.get('layer')} {row['dimensionReadError']}")
            for row in rows if row.get('dimensionReadError') is not None]


def print_gaps(rows, earlier):
    issues = failures(rows, '打印读回')
    if earlier is not None:
        issues.extend(failures(earlier, '独立重开'))
        def handles(records):
            return {str(r['handle']).upper() for r in records if r.get('type') == 'TDbDimension2'}
        for handle in sorted(handles(earlier) - handles(rows)):
            issues.append(dict(check='dimension-readback', object=handle, detail='打印读回缺少独立重开中的尺寸对象'))
    return issues
